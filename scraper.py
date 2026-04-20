import requests
from bs4 import BeautifulSoup
from datetime import datetime
import re
import time

HEADERS = {
    'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36'
}

class NewsScraper:
    def __init__(self, url):
        self.url = url
        self.title = None
        self.content = None
        self.published_date = None

    def fetch(self):
        try:
            response = requests.get(self.url, headers=HEADERS, timeout=10)
            response.raise_for_status()
            response.encoding = response.apparent_encoding
            self._parse(response.text)
            return True
        except requests.RequestException as e:
            print(f"爬取失败: {e}")
            return False

    def _parse(self, html):
        soup = BeautifulSoup(html, 'html.parser')
        self.content = self._extract_content(soup)
        # 列表标题与正文一致：优先使用抓取正文的第一行，避免 h1/站点 title 与正文不符
        self.title = self._title_from_content_first_line(self.content) or self._extract_title(soup)
        self.published_date = self._extract_date(soup)

    def _title_from_content_first_line(self, content):
        """正文首行作为标题（与页面展示的正文首句一致）。"""
        if not content or not str(content).strip():
            return None
        for line in str(content).splitlines():
            t = line.strip()
            if not t:
                continue
            if len(t) > 200:
                t = t[:200].rstrip() + '…'
            return t
        return None

    def _extract_title(self, soup):
        title_tag = soup.find('h1')
        if title_tag:
            return title_tag.get_text(strip=True)

        title_tag = soup.find('title')
        if title_tag:
            return title_tag.get_text(strip=True)

        meta_title = soup.find('meta', attrs={'property': 'og:title'})
        if meta_title:
            return meta_title.get('content', '')

        return '未找到标题'

    def _extract_content(self, soup):
        article = soup.find('article')
        if article:
            return self._clean_text(article)

        content_divs = soup.find_all('div', class_=re.compile(r'article|content|main|text', re.I))
        for div in content_divs:
            text = self._clean_text(div)
            if len(text) > 100:
                return text

        paragraphs = soup.find_all('p')
        texts = [p.get_text(strip=True) for p in paragraphs if p.get_text(strip=True)]
        if texts:
            return '\n\n'.join(texts)

        return soup.get_text(separator='\n', strip=True)[:5000]

    def _extract_date(self, soup):
        date_meta = soup.find('meta', attrs={'property': 'article:published_time'})
        if date_meta:
            date_str = date_meta.get('content', '')
            try:
                return datetime.fromisoformat(date_str.replace('Z', '+00:00'))
            except ValueError:
                pass

        time_tag = soup.find('time')
        if time_tag:
            datetime_attr = time_tag.get('datetime')
            if datetime_attr:
                try:
                    return datetime.fromisoformat(datetime_attr.replace('Z', '+00:00'))
                except ValueError:
                    pass
            date_text = time_tag.get_text(strip=True)
            parsed = self._parse_date_string(date_text)
            if parsed:
                return parsed

        date_patterns = [
            r'(\d{4})[年\-/](\d{1,2})[月\-/](\d{1,2})',
            r'(\d{4})(\d{2})(\d{2})',
        ]
        text = soup.get_text()
        for pattern in date_patterns:
            match = re.search(pattern, text)
            if match:
                try:
                    groups = match.groups()
                    if len(groups) == 3:
                        year, month, day = int(groups[0]), int(groups[1]), int(groups[2])
                        if 1900 <= year <= 2100 and 1 <= month <= 12 and 1 <= day <= 31:
                            return datetime(year, month, day)
                except ValueError:
                    continue

        return datetime.now()

    def _parse_date_string(self, date_str):
        patterns = [
            ('%Y年%m月%d日 %H:%M:%S', re.compile(r'(\d{4})年(\d{1,2})月(\d{1,2})日\s*(\d{1,2}):(\d{2}):(\d{2})')),
            ('%Y年%m月%d日 %H:%M', re.compile(r'(\d{4})年(\d{1,2})月(\d{1,2})日\s*(\d{1,2}):(\d{2})')),
            ('%Y年%m月%d日', re.compile(r'(\d{4})年(\d{1,2})月(\d{1,2})日')),
            ('%Y-%m-%d %H:%M:%S', re.compile(r'(\d{4})-(\d{2})-(\d{2})\s+(\d{2}):(\d{2}):(\d{2})')),
            ('%Y-%m-%d %H:%M', re.compile(r'(\d{4})-(\d{2})-(\d{2})\s+(\d{2}):(\d{2})')),
            ('%Y-%m-%d', re.compile(r'(\d{4})-(\d{2})-(\d{2})')),
        ]

        for fmt, pattern in patterns:
            match = pattern.search(date_str)
            if match:
                try:
                    groups = match.groups()
                    if len(groups) == 6:
                        return datetime(int(groups[0]), int(groups[1]), int(groups[2]),
                                       int(groups[3]), int(groups[4]), int(groups[5]))
                    elif len(groups) == 5:
                        return datetime(int(groups[0]), int(groups[1]), int(groups[2]),
                                       int(groups[3]), int(groups[4]))
                    elif len(groups) == 3:
                        return datetime(int(groups[0]), int(groups[1]), int(groups[2]))
                except ValueError:
                    continue
        return None

    def _clean_text(self, element):
        for tag in element.find_all(['script', 'style', 'nav', 'footer', 'header', 'aside']):
            tag.decompose()

        text = element.get_text(separator='\n', strip=True)
        text = re.sub(r'\n{3,}', '\n\n', text)
        return text

def scrape_news(url):
    scraper = NewsScraper(url)
    if scraper.fetch():
        return {
            'title': scraper.title,
            'content': scraper.content,
            'published_date': scraper.published_date
        }
    return None
