import os
import requests
import json
import re
from dotenv import load_dotenv

from models import AppSettingsModel

load_dotenv()

CATEGORIES = [
    '科技', '财经', '政治', '体育', '娱乐', 
    '教育', '健康', '国际', '社会', '文化', '未分类'
]

class QwenClient:
    """每次请求从 AppSettingsModel + 环境变量读取最新配置（支持前端保存后立即生效）。"""

    def __init__(self):
        pass

    def _runtime(self):
        return AppSettingsModel.get_llm_config_runtime()

    def generate_summary(self, title, content, max_retries=3):
        cfg = self._runtime()
        if not cfg.get('api_key'):
            return {"summary": "未配置 API 密钥（请在界面「模型配置」或环境变量 QWEN_API_KEY 中配置）", "category": "未分类", "quality_score": 0}

        prompt = self._build_summary_prompt(title, content)

        for attempt in range(max_retries):
            try:
                response = self._call_api(prompt, self._runtime())
                if response:
                    return self._parse_summary_response(response)
            except Exception as e:
                print(f"尝试 {attempt + 1} 失败: {e}")
                if attempt == max_retries - 1:
                    return {"summary": f"生成摘要失败: {str(e)}", "category": "未分类", "quality_score": 0}

        return {"summary": "生成摘要失败，请稍后重试", "category": "未分类", "quality_score": 0}

    def _build_summary_prompt(self, title, content):
        truncated_content = content[:3000] if len(content) > 3000 else content
        categories_str = '、'.join(CATEGORIES[:-1])
        
        return f"""你是一个专业的新闻分析助手。请分析以下新闻并返回JSON格式的结果。

新闻标题：{title}
新闻内容：{truncated_content}

请返回以下JSON格式（不要包含任何其他文字，只返回JSON）：
{{
    "summary": "新闻摘要（150-200字，涵盖核心要点）",
    "category": "分类（从以下选择一个：{categories_str}、未分类）",
    "quality_score": 评分（1-10的整数，评估新闻的重要性和信息价值）
}}

要求：
1. 摘要要简洁准确，涵盖核心信息
2. 分类要准确匹配新闻主题
3. 质量评分考虑新闻的时效性、重要性和信息价值"""

    def _parse_summary_response(self, response):
        try:
            json_match = re.search(r'\{[^{}]*\}', response, re.DOTALL)
            if json_match:
                result = json.loads(json_match.group())
                
                summary = result.get('summary', response)
                category = result.get('category', '未分类')
                quality_score = result.get('quality_score', 5)
                
                if category not in CATEGORIES:
                    category = '未分类'
                
                try:
                    quality_score = int(quality_score)
                    quality_score = max(1, min(10, quality_score))
                except (ValueError, TypeError):
                    quality_score = 5
                
                return {
                    "summary": summary,
                    "category": category,
                    "quality_score": quality_score
                }
        except json.JSONDecodeError:
            pass
        
        return {
            "summary": response,
            "category": "未分类",
            "quality_score": 5
        }

    def _call_api(self, prompt, cfg=None):
        cfg = cfg or self._runtime()
        headers = {
            'Authorization': f'Bearer {cfg["api_key"]}',
            'Content-Type': 'application/json'
        }

        payload = {
            'model': cfg['model'],
            'messages': [
                {'role': 'user', 'content': prompt}
            ],
            'max_tokens': cfg['max_tokens'],
            'temperature': cfg['temperature']
        }

        response = requests.post(cfg['api_url'], headers=headers, json=payload, timeout=30)

        if response.status_code == 200:
            result = response.json()
            return self._parse_response(result)
        else:
            raise Exception(f"API错误: {response.status_code} - {response.text}")

    def _parse_response(self, result):
        try:
            if 'choices' in result and len(result['choices']) > 0:
                msg = result['choices'][0].get('message', {})
                return msg.get('content', '')
            elif 'output' in result and 'text' in result['output']:
                return result['output']['text']
            elif 'text' in result:
                return result['text']
            return str(result)
        except Exception as e:
            raise Exception(f"解析响应失败: {e}")

    def estimate_read_time(self, content):
        char_count = len(content)
        minutes = max(1, round(char_count / 500))
        return minutes

    def categorize_by_keywords(self, title, content):
        text = (title + ' ' + content).lower()
        
        category_keywords = {
            '科技': ['科技', '技术', '互联网', 'ai', '人工智能', '手机', '电脑', '软件', '硬件', '芯片', '数据', '算法', '区块链', '云计算'],
            '财经': ['财经', '经济', '股票', '基金', '投资', '金融', '银行', '股市', '基金', '理财', '货币', '汇率', '贸易'],
            '政治': ['政治', '政府', '政策', '国家', '主席', '总统', '部长', '会议', '法律', '法规', '改革'],
            '体育': ['体育', '足球', '篮球', '比赛', '奥运', '冠军', '运动员', '联赛', '世界杯', 'nba'],
            '娱乐': ['娱乐', '电影', '音乐', '明星', '演员', '歌手', '综艺', '电视剧', '娱乐圈'],
            '教育': ['教育', '学校', '大学', '学生', '考试', '高考', '考研', '培训', '课程', '老师'],
            '健康': ['健康', '医疗', '医院', '医生', '疾病', '疫情', '疫苗', '养生', '保健', '治疗'],
            '国际': ['国际', '美国', '日本', '欧洲', '世界', '全球', '外交', '联合国', '国际关系'],
            '社会': ['社会', '民生', '社区', '居民', '城市', '交通', '安全', '事故', '事件'],
            '文化': ['文化', '艺术', '历史', '博物馆', '展览', '文学', '书籍', '传统', '遗产']
        }
        
        for category, keywords in category_keywords.items():
            for keyword in keywords:
                if keyword in text:
                    return category
        
        return '未分类'
