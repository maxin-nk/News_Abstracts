import os
import threading
from flask import Flask, render_template, request, jsonify
from models import init_db, NewsModel, NewsSourceModel, AppSettingsModel
from scraper import scrape_news
from qwen_client import QwenClient, CATEGORIES
from site_discovery import discover_latest_urls

app = Flask(__name__)
app.secret_key = os.environ.get('SECRET_KEY', 'news-abstract-secret-key-2024')

qwen_client = QwenClient()

def enqueue_one_article(url):
    """
    抓取并入库一条新闻，并启动摘要线程。
    成功返回 ({'id', 'url', 'status'}, None)，失败返回 (None, {'url', 'error'})。
    """
    url = (url or '').strip()
    if not url.startswith(('http://', 'https://')):
        return None, {'url': url, 'error': 'URL格式不正确'}

    if NewsModel.exists_by_url(url):
        return None, {'url': url, 'error': '该新闻已存在'}

    news_data = scrape_news(url)
    if not news_data:
        return None, {'url': url, 'error': '无法获取新闻内容'}

    initial_category = qwen_client.categorize_by_keywords(
        news_data['title'],
        news_data['content']
    )
    read_time = qwen_client.estimate_read_time(news_data['content'])

    news_id = NewsModel.create(
        title=news_data['title'],
        url=url,
        content=news_data['content'],
        published_date=news_data['published_date'],
        category=initial_category,
        read_time=read_time
    )

    thread = threading.Thread(target=process_news, args=(news_id,))
    thread.daemon = True
    thread.start()

    return {'id': news_id, 'url': url, 'status': 'processing'}, None

def process_news(news_id):
    news = NewsModel.get_by_id(news_id)
    if not news:
        return

    try:
        result = qwen_client.generate_summary(news['title'], news['content'])
        summary = result.get('summary', '生成摘要失败')
        category = result.get('category', '未分类')
        quality_score = result.get('quality_score', 5)
        
        read_time = qwen_client.estimate_read_time(news['content'])
        
        NewsModel.update_summary(news_id, summary, quality_score)
        NewsModel.update_category(news_id, category)
        NewsModel.update_read_time(news_id, read_time)
        
    except Exception as e:
        print(f"处理新闻 {news_id} 时出错: {e}")
        NewsModel.update_status(news_id, 'failed')

@app.route('/')
def index():
    return render_template('index.html')

@app.route('/api/news', methods=['POST'])
def add_news():
    data = request.get_json()

    if not data:
        return jsonify({'error': '请提供URL'}), 400

    urls = []
    if 'urls' in data:
        urls = data['urls']
    elif 'url' in data:
        urls = [data['url']]
    else:
        return jsonify({'error': '请提供URL'}), 400

    if isinstance(urls, str):
        urls = [u.strip() for u in urls.split('\n') if u.strip()]

    if not urls:
        return jsonify({'error': '请提供URL'}), 400

    results = []
    errors = []

    for url in urls:
        url = url.strip()
        if not url:
            continue
        item, err = enqueue_one_article(url)
        if item:
            results.append(item)
        elif err:
            errors.append(err)

    return jsonify({
        'added': results,
        'errors': errors,
        'message': f'成功添加 {len(results)} 条，失败 {len(errors)} 条'
    })

@app.route('/api/news', methods=['GET'])
def get_all_news():
    category = request.args.get('category', None)
    favorite = request.args.get('favorite', None)
    start_date = request.args.get('start_date', None)
    end_date = request.args.get('end_date', None)
    keyword = request.args.get('keyword', None)

    if start_date or end_date:
        news_list = NewsModel.get_by_date_range(start_date, end_date)
        if keyword:
            keyword = keyword.lower()
            news_list = [
                n for n in news_list
                if keyword in (n.get('title') or '').lower()
                or keyword in (n.get('summary') or '').lower()
                or keyword in (n.get('tags') or '').lower()
            ]
        if category and category != 'all':
            news_list = [n for n in news_list if n.get('category') == category]
        elif favorite == 'true':
            news_list = [n for n in news_list if n.get('favorite')]
    elif category and category != 'all':
        news_list = NewsModel.get_by_category(category)
    elif favorite == 'true':
        news_list = NewsModel.get_favorites()
    else:
        news_list = NewsModel.get_all()

    return jsonify({'news': news_list})

@app.route('/api/news/<int:news_id>', methods=['GET'])
def get_news(news_id):
    news = NewsModel.get_by_id(news_id)
    if not news:
        return jsonify({'error': '新闻不存在'}), 404
    return jsonify(news)

@app.route('/api/news/<int:news_id>', methods=['DELETE'])
def delete_news(news_id):
    news = NewsModel.get_by_id(news_id)
    if not news:
        return jsonify({'error': '新闻不存在'}), 404

    NewsModel.delete(news_id)
    return jsonify({'message': '删除成功'})

@app.route('/api/news/<int:news_id>/refresh', methods=['POST'])
def refresh_news(news_id):
    news = NewsModel.get_by_id(news_id)
    if not news:
        return jsonify({'error': '新闻不存在'}), 404

    NewsModel.update_status(news_id, 'processing')

    thread = threading.Thread(target=process_news, args=(news_id,))
    thread.daemon = True
    thread.start()

    return jsonify({'message': '正在重新生成摘要', 'id': news_id})

@app.route('/api/news/<int:news_id>/favorite', methods=['POST'])
def toggle_favorite(news_id):
    news = NewsModel.get_by_id(news_id)
    if not news:
        return jsonify({'error': '新闻不存在'}), 404

    new_status = NewsModel.toggle_favorite(news_id)
    return jsonify({'favorite': new_status})

@app.route('/api/news/<int:news_id>/tags', methods=['POST'])
def update_tags(news_id):
    news = NewsModel.get_by_id(news_id)
    if not news:
        return jsonify({'error': '新闻不存在'}), 404

    data = request.get_json()
    tags = data.get('tags', '')
    NewsModel.update_tags(news_id, tags)
    return jsonify({'message': '标签更新成功'})

@app.route('/api/news/<int:news_id>/category', methods=['POST'])
def update_category(news_id):
    news = NewsModel.get_by_id(news_id)
    if not news:
        return jsonify({'error': '新闻不存在'}), 404

    data = request.get_json()
    category = data.get('category', '未分类')
    NewsModel.update_category(news_id, category)
    return jsonify({'message': '分类更新成功'})

@app.route('/api/news/batch-delete', methods=['POST'])
def batch_delete():
    data = request.get_json()
    ids = data.get('ids', [])

    if not ids:
        return jsonify({'error': '请选择要删除的新闻'}), 400

    count = NewsModel.delete_batch(ids)
    return jsonify({'message': f'成功删除 {count} 条新闻', 'count': count})

@app.route('/api/stats', methods=['GET'])
def get_stats():
    stats = NewsModel.get_stats()
    return jsonify(stats)

@app.route('/api/categories', methods=['GET'])
def get_categories():
    categories = NewsModel.get_categories()
    return jsonify({'categories': categories})

@app.route('/api/category-presets', methods=['GET'])
def category_presets():
    """与摘要模型一致的可选分类，供手动归类。"""
    return jsonify({'categories': CATEGORIES})

@app.route('/api/llm-config', methods=['GET'])
def get_llm_config():
    """返回当前生效的大模型连接参数（不含明文 API Key）。"""
    cfg = AppSettingsModel.get_llm_config_runtime()
    return jsonify({
        'api_url': cfg['api_url'],
        'model': cfg['model'],
        'max_tokens': cfg['max_tokens'],
        'temperature': cfg['temperature'],
        'api_key_configured': bool(cfg.get('api_key')),
        'api_key_from_db': AppSettingsModel.has_stored_api_key(),
    })

@app.route('/api/llm-config', methods=['POST'])
def save_llm_config():
    """保存大模型配置；密钥留空表示不修改，除非 clear_api_key 为 true。"""
    data = request.get_json() or {}

    if 'api_url' in data:
        url = (data.get('api_url') or '').strip()
        if url:
            AppSettingsModel.set('llm_api_url', url)
        else:
            AppSettingsModel.delete('llm_api_url')

    if 'model' in data:
        model = (data.get('model') or '').strip()
        if model:
            AppSettingsModel.set('llm_model', model)
        else:
            AppSettingsModel.delete('llm_model')

    if 'max_tokens' in data:
        try:
            mt = int(data.get('max_tokens'))
            mt = max(64, min(mt, 8192))
            AppSettingsModel.set('llm_max_tokens', str(mt))
        except (TypeError, ValueError):
            AppSettingsModel.delete('llm_max_tokens')

    if 'temperature' in data:
        try:
            t = float(data.get('temperature'))
            t = max(0.0, min(t, 2.0))
            AppSettingsModel.set('llm_temperature', str(t))
        except (TypeError, ValueError):
            AppSettingsModel.delete('llm_temperature')

    if data.get('clear_api_key') is True:
        AppSettingsModel.delete('llm_api_key')
    elif 'api_key' in data:
        key = data.get('api_key')
        if isinstance(key, str) and key.strip():
            AppSettingsModel.set('llm_api_key', key.strip())

    return jsonify({'message': '模型配置已保存'})

@app.route('/api/analyze-site', methods=['POST'])
def analyze_site():
    """
    根据粘贴的站内任意链接解析主站，发现最新若干条文章 URL 并入库摘要。
    JSON: { "url": "https://站点/任意路径...", "max_count": 5 }（max_count 可选，1–50，默认 5）
    """
    data = request.get_json() or {}
    seed = (data.get('url') or '').strip()
    if not seed.startswith(('http://', 'https://')):
        return jsonify({'error': '请提供有效的 http(s) 链接'}), 400

    try:
        raw = data.get('max_count', data.get('count', 5))
        max_count = int(raw)
    except (TypeError, ValueError):
        max_count = 5
    max_count = max(1, min(max_count, 50))

    try:
        info = discover_latest_urls(seed, max_count=max_count)
    except ValueError as e:
        return jsonify({'error': str(e)}), 400
    except Exception as e:
        return jsonify({'error': f'站点解析失败: {e}'}), 400

    discovered = info.get('discovered') or []
    if not discovered:
        return jsonify({
            'error': '未能从该站点发现文章链接，可换用首页链接或改用手动单条添加',
            'base': info.get('base'),
            'source': info.get('source'),
        }), 400

    results = []
    errors = []
    for u in discovered:
        item, err = enqueue_one_article(u)
        if item:
            results.append(item)
        elif err:
            errors.append(err)

    msg = f"主站 {info.get('base', '')}：发现 {len(discovered)} 条，成功入库 {len(results)} 条"
    if errors:
        msg += f"，跳过 {len(errors)} 条"

    return jsonify({
        'base': info.get('base'),
        'source': info.get('source'),
        'feed_url': info.get('feed_url'),
        'discovered': discovered,
        'added': results,
        'errors': errors,
        'message': msg,
    })

@app.route('/api/sources', methods=['GET'])
def get_sources():
    sources = NewsSourceModel.get_all()
    return jsonify({'sources': sources})

@app.route('/api/sources', methods=['POST'])
def add_source():
    data = request.get_json()
    name = data.get('name', '')
    url = data.get('url', '')
    source_type = data.get('type', 'rss')

    if not name or not url:
        return jsonify({'error': '请提供名称和URL'}), 400

    try:
        source_id = NewsSourceModel.create(name, url, source_type)
        return jsonify({'id': source_id, 'message': '添加成功'})
    except Exception as e:
        return jsonify({'error': str(e)}), 400

@app.route('/api/sources/<int:source_id>', methods=['DELETE'])
def delete_source(source_id):
    NewsSourceModel.delete(source_id)
    return jsonify({'message': '删除成功'})

@app.route('/api/sources/<int:source_id>/toggle', methods=['POST'])
def toggle_source(source_id):
    new_status = NewsSourceModel.toggle_enabled(source_id)
    if new_status is not None:
        return jsonify({'enabled': new_status})
    return jsonify({'error': '源不存在'}), 404

init_db()

if __name__ == '__main__':
    app.run(debug=True, host='0.0.0.0', port=5000)
