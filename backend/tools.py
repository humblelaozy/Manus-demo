# 定义工具列表
# 这里维护模型能够调用的工具定义

TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "web_search",
            "description": "通用搜索工具：输入关键词，返回相关网页标题与链接摘要。",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": "搜索关键词或问题",
                    },
                    "top_k": {
                        "type": "integer",
                        "description": "返回结果条数，默认 5",
                        "minimum": 1,
                        "maximum": 10,
                    },
                },
                "required": ["query"],
            },
        },
    }
]


def get_tools_description():
    tools_desc = []
    for tool in TOOLS:
        func = tool["function"]
        desc = f"工具名称: {func['name']}\n工具描述: {func['description']}\n参数: {func['parameters']}"
        tools_desc.append(desc)
    return "\n\n".join(tools_desc)


def web_search(query: str, top_k: int = 5):
    """
    使用 Bing 中国版搜索（国内可访问）。
    返回结构:
    [
      {"title": "...", "url": "...", "snippet": "..."}
    ]
    """
    import httpx
    import re
    from html import unescape

    if not query:
        return []

    top_k = max(1, min(int(top_k), 10))
    
    # Bing 中国版
    url = "https://cn.bing.com/search"
    params = {"q": query, "count": top_k}
    headers = {
        "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/webp,*/*;q=0.8",
        "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
    }

    try:
        with httpx.Client(timeout=15.0, headers=headers, follow_redirects=True) as client:
            resp = client.get(url, params=params)
            resp.raise_for_status()
            html = resp.text
    except Exception as e:
        return [{"title": "搜索失败", "url": "", "snippet": f"网络请求错误: {str(e)}"}]

    results = []
    
    # Bing 搜索结果的 HTML 结构解析
    # 主要结构: <li class="b_algo">...<h2><a href="URL">TITLE</a></h2>...<p>SNIPPET</p>...</li>
    
    # 方法1: 使用正则匹配 b_algo 块
    blocks = re.findall(r'<li class="b_algo"[^>]*>(.*?)</li>', html, re.S)
    
    for block in blocks:
        # 提取标题和链接
        title_match = re.search(r'<h2[^>]*>.*?<a[^>]*href="([^"]*)"[^>]*>(.*?)</a>', block, re.S)
        if not title_match:
            continue
        
        url_val = unescape(title_match.group(1))
        title = unescape(re.sub(r'<[^>]+>', '', title_match.group(2))).strip()
        
        # 提取摘要
        snippet = ""
        snippet_match = re.search(r'<p[^>]*>(.*?)</p>', block, re.S)
        if snippet_match:
            snippet = unescape(re.sub(r'<[^>]+>', '', snippet_match.group(1))).strip()
        
        if not snippet:
            # 备用：从 b_caption 中提取
            caption_match = re.search(r'<div class="b_caption"[^>]*>(.*?)</div>', block, re.S)
            if caption_match:
                snippet = unescape(re.sub(r'<[^>]+>', '', caption_match.group(1))).strip()
        
        if title and url_val:
            results.append({"title": title, "url": url_val, "snippet": snippet[:200]})
        
        if len(results) >= top_k:
            break

    if not results:
        # 调试：如果没有结果，返回原始 HTML 片段帮助诊断
        sample = html[:500] if len(html) > 500 else html
        return [{"title": "未解析到结果", "url": "", "snippet": f"页面长度: {len(html)}，请检查网络。"}]

    return results


TOOL_FUNCTIONS = {
    "web_search": web_search,
}
