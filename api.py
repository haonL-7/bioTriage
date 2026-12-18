"""
益生菌/代谢物证据评估系统 - FastAPI 后端
集成 DeepSeek API 进行 AI 增强分析
"""
import json
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "lightweight"))
try:
    from design_tier import classify_design
except Exception:  # 部署包缺 lightweight/ 时不能让整个函数起不来
    def classify_design(title, abstract=""):
        return "unknown", ""
from collections import defaultdict
from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, HTMLResponse, RedirectResponse
from typing import Optional
from openai import OpenAI
from sqlalchemy.orm import Session

from accounts import (
    get_db,
    init_db,
    load_user,
    record_evaluation,
    reserve_ai_quota,
    router as accounts_router,
    user_api_key,
)

# ==================== 速率限制 ====================

# AI 分析配额（按账号分档）由 accounts 包实现：
#   匿名 = AI_DAILY_QUOTA_ANON(默认 1) 次/IP/天
#   ORCID 登录 = AI_DAILY_QUOTA_PER_USER(默认 5) 次/人/天
# 通用限流（60 次/分钟/IP）仍由下方中间件负责。


# Per-IP 学术助手专用限流: 50 次/天/IP（相对 AI 分析更宽松，供课题组共享）
_rag_rate_window = 86400  # 24 hours in seconds
_rag_rate_limit = 50
_rag_usage = defaultdict(list)  # IP → [timestamps]


def _check_rag_rate(ip: str) -> tuple[bool, int]:
    now = time.time()
    window_start = now - _rag_rate_window
    _rag_usage[ip] = [t for t in _rag_usage[ip] if t > window_start]
    used = len(_rag_usage[ip])
    remaining = max(0, _rag_rate_limit - used)
    return (used < _rag_rate_limit, remaining)


def _record_rag_call(ip: str):
    _rag_usage[ip].append(time.time())


# Per-IP general rate limiter: 60 requests per minute for all endpoints
_general_rate_window = 60
_general_rate_limit = 60
_general_usage = defaultdict(list)


def _check_general_rate(ip: str) -> bool:
    now = time.time()
    window_start = now - _general_rate_window
    _general_usage[ip] = [t for t in _general_usage[ip] if t > window_start]
    return len(_general_usage[ip]) < _general_rate_limit


def _record_general_call(ip: str):
    _general_usage[ip].append(time.time())


# ==================== 初始化 FastAPI 应用 ====================
app = FastAPI(
    title="证据评估系统 API",
    description="益生菌/代谢物证据等级评估 — 本地知识库 + DeepSeek AI 增强",
    version="2.0.0"
)

# ⚠️  CORS: Only allow your own domains, not "*"
# 账户页发布在 GitHub Pages（跨站调用本后端），因此 origin 必须显式包含它；
# 认证走 Authorization: Bearer，故方法/头按账户页实际用到的集合列出（GET 只读 + POST/DELETE 收藏）。
ALLOWED_ORIGINS = [
    "https://haonl-7.github.io",
    "https://haonl-7.github.io/bioTriage",
    "http://localhost:3000",
    "http://localhost:8000",
    "http://127.0.0.1:8000",
]

app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS,
    allow_credentials=True,
    # PATCH：账户页（GitHub Pages 跨站）的管理员端点需要改配额/封禁
    allow_methods=["GET", "POST", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "Accept"],
)

# ==================== 初始化 DeepSeek 客户端 ====================
# 优先读环境变量；本地开发若未设置，则从同目录 .env 读取（.env 已被 .gitignore 忽略，不会提交）
if not os.getenv("DEEPSEEK_API_KEY"):
    _env_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env")
    if os.path.exists(_env_path):
        with open(_env_path, "r", encoding="utf-8") as _f:
            for _line in _f:
                _line = _line.strip()
                if _line.startswith("DEEPSEEK_API_KEY=") and not _line.startswith("#"):
                    os.environ["DEEPSEEK_API_KEY"] = _line.split("=", 1)[1].strip()
                    break

# ==================== 个人账户系统 ====================
# 建表（users / stars / evaluations / usage_counters）并挂载 /api/auth、/api/me 端点。
# 数据库不可用（云函数冷启动挂起、网络不可达、口令错、缺驱动）不得让整站 import 失败：
# / 与 /api/evaluate_*、/api/knowledge_base、/api/doi_abstract 都不碰数据库，
# 账户端点各自降级（见 accounts/router.account_db_guard），首个账户请求会自动重试建表。
try:
    init_db()
except Exception as exc:  # noqa: BLE001 - 账户库故障不能成为整站单点
    print(
        f"[警告] 账户数据库初始化失败（{type(exc).__name__}: {exc}）："
        "账户功能不可用，首页与知识库等只读接口不受影响；"
        "首个账户请求会再次尝试初始化。"
    )
app.include_router(accounts_router)

# ==================== 初始化 DeepSeek 客户端 ====================
DEEPSEEK_API_KEY = os.getenv("DEEPSEEK_API_KEY")
_deepseek_client = None


def get_deepseek_client(api_key: str | None = None) -> OpenAI:
    """惰性创建客户端：缺少 API Key 不再阻塞启动，只在真正调用 AI 分析时报错。

    传入 api_key 时按 BYOK 用该用户自己的密钥现建客户端，不写入全局缓存。
    """
    global _deepseek_client
    if api_key:
        return OpenAI(api_key=api_key, base_url="https://api.deepseek.com")
    if _deepseek_client is None:
        if not DEEPSEEK_API_KEY:
            raise RuntimeError(
                "DEEPSEEK_API_KEY environment variable is required. "
                "Set it via: export DEEPSEEK_API_KEY=your-key-here"
            )
        _deepseek_client = OpenAI(
            api_key=DEEPSEEK_API_KEY,
            base_url="https://api.deepseek.com",
        )
    return _deepseek_client

# ==================== 加载本地知识库 ====================
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
KB_PATH = os.path.join(BASE_DIR, "knowledge_base.json")

try:
    with open(KB_PATH, "r", encoding="utf-8") as f:
        KNOWLEDGE_BASE = json.load(f)
    prob_count = len(KNOWLEDGE_BASE.get("probiotics", []))
    meta_count = len(KNOWLEDGE_BASE.get("metabolites", []))
    print(f"[启动] 知识库加载成功: {prob_count} 益生菌 + {meta_count} 代谢物")
except FileNotFoundError:
    print(f"[警告] 未找到知识库文件 {KB_PATH}")
    KNOWLEDGE_BASE = {"probiotics": [], "metabolites": []}
except json.JSONDecodeError as e:
    print(f"[错误] 知识库 JSON 解析失败: {e}")
    KNOWLEDGE_BASE = {"probiotics": [], "metabolites": []}


# ==================== 加载学术助手语料 ====================
DOCS_PATH = os.path.join(BASE_DIR, "documents.json")
try:
    with open(DOCS_PATH, "r", encoding="utf-8") as f:
        DOCUMENTS = json.load(f).get("documents", [])
    print(f"[启动] 学术助手语料加载成功: {len(DOCUMENTS)} 篇文献")
except FileNotFoundError:
    print(f"[警告] 未找到语料文件 {DOCS_PATH}")
    DOCUMENTS = []
except json.JSONDecodeError as e:
    print(f"[错误] 语料 JSON 解析失败: {e}")
    DOCUMENTS = []


# ==================== 学术助手检索层（rag 包） ====================
CORPUS_DIR = os.path.join(BASE_DIR, "corpus")
_RAG_INDEX = None
_RAG_FINGERPRINT = ""


def _get_rag_index():
    """惰性构建 rag 索引；语料缺失或依赖异常时返回 False，自动回退旧词频检索。"""
    global _RAG_INDEX, _RAG_FINGERPRINT
    if _RAG_INDEX is not None:
        return _RAG_INDEX
    try:
        from rag.index import RagIndex, load_corpus
        docs = load_corpus(CORPUS_DIR)
        if docs:
            import hashlib
            ids = "|".join(sorted(str(d.get("id", "")) for d in docs))
            _RAG_FINGERPRINT = hashlib.sha1(ids.encode("utf-8")).hexdigest()[:16]
        _RAG_INDEX = RagIndex(docs) if docs else False
        print(f"[启动] rag 索引就绪: {len(docs)} 篇（{CORPUS_DIR}）")
    except Exception as e:
        print(f"[警告] rag 索引不可用，回退旧词频检索: {e}")
        _RAG_INDEX = False
    return _RAG_INDEX


def _to_context_doc(doc):
    """corpus schema -> rag_answer 期望的 cite/passage 契约。"""
    authors = str(doc.get("authors") or "").strip()
    year = doc.get("year")
    cite = (authors + (", %s" % year if year else "")) if authors else str(doc.get("title") or "")
    return dict(doc, cite=cite, passage=str(doc.get("abstract") or ""))


def _retrieve_chunks(query, top_k=3, domains=None):
    """优先走 rag 索引（多学科语料 + 双语扩展）；不可用时回退旧词频检索。"""
    index = _get_rag_index()
    if index:
        hits = index.search_with_fallback(query, domains=domains, top_k=top_k)
        return [_to_context_doc(doc) for _, doc in hits]
    return _retrieve_chunks_legacy(query, top_k)


# ==================== 工具函数 ====================

def search_knowledge(query: str) -> Optional[dict]:
    """
    在知识库中搜索匹配 query 的条目
    支持按菌株名、代谢物名、功能声称匹配（不区分大小写）
    """
    if not KNOWLEDGE_BASE:
        return None

    query_lower = query.strip().lower()
    best_match = None
    best_score = 0

    # 搜索 probiotics 和 metabolites 两个类别
    for category in ["probiotics", "metabolites"]:
        for item in KNOWLEDGE_BASE.get(category, []):
            score = 0
            name_cn = item.get("name", "").lower()
            name_en = item.get("name_en", "").lower()
            summary = item.get("summary", "").lower()
            summary_en = item.get("summary_en", "").lower()

            # 中文名称精确匹配
            if query_lower in name_cn:
                score += 5
            # 英文名称匹配
            if query_lower in name_en:
                score += 3
            # 摘要中包含关键词
            if query_lower in summary:
                score += 2
            if query_lower in summary_en:
                score += 1
            # Token 级匹配（处理多词查询）
            query_tokens = query_lower.split()
            for token in query_tokens:
                if token in name_cn or token in name_en:
                    score += 2

            if score > best_score:
                best_score = score
                best_match = {**item, "category": category}

    return best_match


def build_kb_context() -> str:
    """
    将本地知识库的关键信息构建为注入 DeepSeek 系统提示的上下文
    """
    lines = ["## 本地知识库已收录条目\n"]
    for cat, label in [("probiotics", "益生菌"), ("metabolites", "代谢物")]:
        lines.append(f"### {label}")
        for item in KNOWLEDGE_BASE.get(cat, []):
            lines.append(f"- **{item['name']}** ({item.get('name_en', '')})")
            lines.append(f"  证据等级: {item.get('evidence_level', 'N/A')}")
            scores = item.get("scores", {})
            lines.append(f"  评分: 有效性={scores.get('effectiveness','?')}, 安全性={scores.get('safety','?')}, 可及性={scores.get('accessibility','?')}, 证据强度={scores.get('evidence_strength','?')}")
            lines.append(f"  摘要: {item.get('summary', '')[:200]}...")
            lines.append("")
    return "\n".join(lines)


# ==================== DeepSeek AI 分析 ====================

SYSTEM_PROMPT = """你是一个专业的猪肠道微生物组与表观遗传学证据评估助手。
你的任务是基于用户输入的益生菌、代谢物或其他关键词，结合本地知识库和你的专业知识，对证据进行结构化评估。

## 证据等级标准（参照已发表论文的四级框架）

**益生菌功能声称（4级）：**
- Level 1：关联推断（共现网络分析、丰度-表型统计关联、体外实验、同属异种间接证据）
- Level 2：中度推断（猪模型中直接验证了效应分子功能，附机制通路数据，但不区分菌株来源）
- Level 3：强推断（小鼠单菌定植因果验证，人源菌株）
- Level 4：确立证据（猪源菌株在断奶仔猪中的单菌定植实验，经独立重复证实）

**代谢物四维矩阵（双向通路评估）：**
- 正向通路（Forward）：Level 0(无证据) → Level 1(关联推断/体外) → Level 2a(猪体外) → Level 2b(猪体内) → Level 3(因果验证) → Level 4(跨代证据)
- 反向通路（Reverse）：同上分级
- 耦合验证（Coupling）：Level 0(无) → Level 1(独立验证) → Level 2(同实验观察) → Level 3(干预因果) → Level 4(跨尺度耦合)
- 测量深度（Measurement）：Level 0(单隔室单时间点) → Level 1(多隔室或多时间点) → Level 2(多隔室+多时间点+多组学)

## 输出格式

你必须仅输出一个合法的 JSON 对象，不要包含任何其他文字、代码块标记或解释：

{
  "name": "中文名称",
  "name_en": "英文名称",
  "type": "probiotics 或 metabolites",
  "evidence_level": "证据等级，如 Level 2b",
  "scores": {
    "effectiveness": 0到5的整数,
    "safety": 0到5的整数,
    "accessibility": 0到5的整数,
    "evidence_strength": 0到5的整数
  },
  "summary": "基于现有科学证据的中文摘要（200-400字），概述验证状态和主要证据缺口",
  "summary_en": "English summary of verification status and key evidence gaps",
  "key_references": ["与评估相关的关键文献描述", "格式：Author (Year) Key Finding"],
  "research_priority": "P1/P2/P3 或 N/A（仅代谢物适用）",
  "confidence": "high / medium / low（此评估的信心水平）"
}

## 文献来源质量限制
评估时必须严格遵守以下文献筛选标准：
- 仅引用经同行评审（peer-reviewed）的正式出版物
- 排除以下来源：预印本服务器（bioRxiv、arXiv 等）、掠夺性期刊（predatory journals）、会议摘要、学位论文、未发表数据
- 优先引用以下高可信度期刊来源：Nature 系列、Science 系列、Cell 系列、Gut、Gut Microbes、Microbiome、ISME Journal、mBio、mSystems、Applied and Environmental Microbiology、Journal of Animal Science and Biotechnology、Animal Microbiome 等主流微生物组/动物科学期刊
- 若某一结论仅来自低可信度来源（影响因子 < 2 或未被 SCI 收录），必须在 summary 中明确标注"该结论基于较低质量证据来源"
- 若无法找到高质量来源支持某一结论，应在该维度评分上保守赋值为 0 或 1，并在 summary 中如实说明证据不足
- 引用格式统一为：Author et al. (Year) Journal Abbreviation, Key Finding. PMID: xxxxxxxx（如有）

## 注意事项
1. 优先使用本地知识库中的已有数据
2. 如果用户查询的条目未收录，基于你的专业知识给出合理评估，并将 confidence 设为 "low"
3. 评分（0-5）应保守赋值：0=无证据，1=关联推断，2=初步验证，3=直接验证，4=强因果验证，5=确立+独立重复
4. summary 应明确区分"已有验证"和"证据缺口"
5. 如果查询的是甲基化/表观遗传/屏障功能等通路机制，请将其映射到共代谢框架中评估
6. 如查询内容超出你的知识范围或仅有低质量文献支持，confidence 必须设为 "low"，并在 summary 开头注明"[注意：该评估基于有限的高质量证据]" """


def analyze_with_deepseek(question: str, kb_context: str) -> dict:
    """
    调用 DeepSeek API 进行证据评估分析
    先注入本地知识库上下文，让 DeepSeek 综合本地数据 + 自身知识给出评估
    """
    user_message = f"""## 用户查询
{question}

{kb_context}

请基于以上本地知识库数据和你的专业知识，对该查询进行结构化证据评估。直接输出 JSON，不要包含任何其他文字。"""

    try:
        response = get_deepseek_client().chat.completions.create(
            model="deepseek-chat",
            messages=[
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": user_message},
            ],
            temperature=0.3,   # 低温度保证输出稳定性
            max_tokens=2048,
            extra_body={
                "enable_search": True,   # 启用 DeepSeek 联网搜索
            },
        )

        raw = response.choices[0].message.content.strip()

        # 清理可能的 markdown 代码块标记
        if raw.startswith("```"):
            raw = raw.split("\n", 1)[-1]
            if raw.endswith("```"):
                raw = raw[:-3]
            raw = raw.strip()
        # 有时 DeepSeek 返回 ```json ... ``` 格式
        if raw.startswith("json"):
            raw = raw[4:].strip()

        result = json.loads(raw)

        # 确保必需字段存在
        result.setdefault("type", "unknown")
        result.setdefault("confidence", "medium")
        result.setdefault("key_references", [])
        result.setdefault("research_priority", "N/A")
        result.setdefault("scores", {
            "effectiveness": 0,
            "safety": 0,
            "accessibility": 0,
            "evidence_strength": 0
        })

        return result

    except json.JSONDecodeError as e:
        print(f"[DeepSeek] JSON 解析失败: {e}")
        print(f"[DeepSeek] 原始响应: {raw[:500] if 'raw' in dir() else 'N/A'}")
        return {
            "name": question,
            "name_en": question,
            "type": "unknown",
            "evidence_level": "N/A",
            "scores": {"effectiveness": 0, "safety": 0, "accessibility": 0, "evidence_strength": 0},
            "summary": f"AI 分析结果解析失败，请稍后重试。原始响应片段：{raw[:200] if 'raw' in dir() else '无输出'}",
            "summary_en": "AI analysis parse error.",
            "key_references": [],
            "research_priority": "N/A",
            "confidence": "low",
            "error": str(e)
        }
    except Exception as e:
        print(f"[DeepSeek] API 调用失败: {e}")
        return {
            "name": question,
            "name_en": question,
            "type": "unknown",
            "evidence_level": "N/A",
            "scores": {"effectiveness": 0, "safety": 0, "accessibility": 0, "evidence_strength": 0},
            "summary": f"DeepSeek API 调用失败：{str(e)}",
            "summary_en": f"DeepSeek API error: {str(e)}",
            "key_references": [],
            "research_priority": "N/A",
            "confidence": "low",
            "error": str(e)
        }


# ==================== 学术助手 RAG（检索 + DeepSeek 接地问答） ====================
import re

# 中文术语 → 英文同义词映射（轻量双语检索：中文提问也能命中英文摘要）
_RAG_SYNONYMS = {
    "琥珀酸利用菌": ["succinate-utilizer", "succinatutens", "phascolarctobacterium"],
    "琥珀酸": ["succinate", "succinic"],
    "丙酸": ["propionate", "propionic"],
    "背膘": ["backfat", "fat accumulation", "fat deposition"],
    "植物乳杆菌": ["lactobacillus plantarum", "l. plantarum", "lactiplantibacillus plantarum", "lactiplantibacillus"],
    "乳酸菌": ["lactobacillus", "lactobacilli"],
    "断奶": ["wean", "weaned", "weaning"],
    "仔猪": ["piglet", "piglets"],
    "猪": ["pig", "pigs", "porcine", "swine"],
    "肠道": ["gut", "intestinal", "gastrointestinal"],
    "定植": ["colonization", "colonisation", "persist", "predominate"],
    "生长性能": ["growth performance", "average daily gain", "weight gain"],
    "猪肉品质": ["pork quality", "meat quality"],
    "肝脏": ["liver", "hepatic"],
    "胆固醇": ["cholesterol"],
    "饲喂": ["dietary", "feeding", "fed", "supplementation", "administered"],
    "代谢": ["metabolism", "metabolic", "metabolite"],
    "表观遗传": ["epigenetic"],
    "炎症": ["inflammat", "tlr4"],
    "脂肪酸": ["fatty acid", "scfa", "short-chain fatty acid"],
    "氨基酸": ["amino acid", "arginine"],
    "腹泻": ["diarrhea"],
    "死亡率": ["mortality"],
    "日增重": ["daily weight gain", "average daily gain"],
    "饲料转化": ["feed conversion", "fcr", "food conversion"],
}


def _retrieve_chunks_legacy(query: str, top_k: int = 3) -> list:
    """
    轻量双语词频检索：对每篇 doc 的 cite+title+passage 做 token 重叠计数，取 top_k。
    中文提问先经 _RAG_SYNONYMS 映射到英文同义词，英文提问直接用词级 token。
    不引入 torch / sentence-transformers / 向量库。
    """
    if not DOCUMENTS:
        return []
    q = (query or "").strip().lower()
    if not q:
        return []

    terms = set()
    for cn, ens in _RAG_SYNONYMS.items():
        if cn in q:
            terms.update(ens)
    for tok in re.findall(r"[a-z0-9][a-z0-9\-]*", q):
        if len(tok) >= 3:
            terms.add(tok)

    if not terms:
        return []

    scored = []
    for doc in DOCUMENTS:
        blob = " ".join([
            str(doc.get("cite", "")),
            str(doc.get("title", "")),
            str(doc.get("passage", "")),
        ]).lower()
        score = 0
        for t in terms:
            if t in blob:
                score += max(1, len(t) // 4)
        if score > 0:
            scored.append((score, doc))

    scored.sort(key=lambda x: x[0], reverse=True)
    return [doc for _, doc in scored[:top_k]]


def _is_chinese(text: str) -> bool:
    return any("一" <= ch <= "鿿" for ch in text)


RAG_SYSTEM_PROMPT = """你是一个学术文献问答助手，服务于一个共享的科研课题组。你只能依据用户消息中提供的"检索片段"回答问题。

## 硬性规则
1. 只基于提供的检索片段回答；禁止编造任何数据、结论或参考文献。
2. 如果检索片段中没有与问题相关的信息，直接回复"暂无相关资料"，不要延伸、猜测或补充。
3. 不得自行生成参考文献；只能引用检索片段中出现的文献标题与来源。
4. 回答语言必须与用户问题的语言一致（用户用中文则用中文，用英文则用英文）——以「用户问题」正文的语言为准，不要因为检索片段是中文就改用中文。
5. 回答末尾用一行标注信息来源文献（作者 + 年份 + 期刊）。PMID/DOI 只在检索片段明确给出时才照抄，绝不编造。
6. 回答要简洁、学术化；不要使用表情符号或多余的语气词。
7. 每条引用都要标出它来自哪个频道（检索片段方括号内的领域字段）；不同频道/领域的结论不得拼接成一条因果链。
8. 若检索片段只覆盖问题的一部分，明确指出缺口，不要用常识补全。
9. 检索片段里的 "design L1a–L4" 是规则脚本按研究设计给出的强度层级（不是模型判断，unknown 表示无足够线索）；引用该文献时照抄这个层级即可，不要自己另定层级。"""


def rag_answer(question: str, chunks: list, api_key: str | None = None) -> tuple:
    """调用 DeepSeek，基于检索片段生成带来源的答案。返回 (answer, sources)。"""
    context_lines = []
    tiers = {}
    for i, doc in enumerate(chunks, 1):
        cite = doc.get("cite", "")
        passage = doc.get("passage", "")
        tier = str(doc.get("confidence") or "")
        if not tier:
            tier, _cue = classify_design(str(doc.get("title") or ""), str(doc.get("abstract") or passage))
        tiers[i] = tier
        ids = []
        if doc.get("pmid"):
            ids.append(f"PMID: {doc['pmid']}")
        if doc.get("doi"):
            ids.append(f"DOI: {doc['doi']}")
        id_str = (" | " + " | ".join(ids)) if ids else ""
        meta = " | ".join(x for x in (doc.get("domain", ""), doc.get("evidence_level", ""),
                                      ("design " + tier if tier and tier != "unknown" else "")) if x)
        context_lines.append(f"[{i}] ({meta}) {cite}{id_str}\n    {passage[:1600]}")
    context = "\n\n".join(context_lines)

    lang_hint = "请用中文回答。" if _is_chinese(question) else "Answer in English."
    user_message = f"""## 用户问题
{question}

## 检索片段
{context}

{lang_hint}
请基于以上检索片段回答问题。"""

    try:
        response = get_deepseek_client(api_key).chat.completions.create(
            model="deepseek-chat",
            messages=[
                {"role": "system", "content": RAG_SYSTEM_PROMPT},
                {"role": "user", "content": user_message},
            ],
            temperature=0.2,
            max_tokens=1024,
        )
        answer = response.choices[0].message.content.strip()
    except Exception as e:
        print(f"[RAG] DeepSeek API 调用失败: {e}")
        status = getattr(e, "status_code", None)
        if api_key and status in (401, 402, 403):
            answer = ("你自带的 DeepSeek 密钥被拒绝（HTTP %s）。"
                      "请到账户页更新密钥，或删除它改用本站免费额度。" % status)
        else:
            answer = f"AI 服务暂时不可用，请稍后重试。（错误：{e}）"

    sources = []
    for idx, doc in enumerate(chunks, 1):
        tier = tiers.get(idx) or str(doc.get("confidence") or "")
        cue = str(doc.get("confidence_cue") or "")
        if not tier:
            tier, cue = classify_design(str(doc.get("title") or ""), str(doc.get("abstract") or doc.get("passage") or ""))
        src = {
            "cite": doc.get("cite", ""),
            "title": doc.get("title", ""),
            "year": doc.get("year", ""),
            "journal": doc.get("journal", ""),
            "domain": doc.get("domain", ""),
            "evidence_level": doc.get("evidence_level", ""),
            "significance": doc.get("significance", ""),
            "url": doc.get("url", ""),
            "quality": doc.get("quality", 0),
            "confidence": tier,
            "confidence_cue": cue,
        }
        if doc.get("pmid"):
            src["pmid"] = doc["pmid"]
        if doc.get("doi"):
            src["doi"] = doc["doi"]
        sources.append(src)

    return answer, sources


# ==================== 全局中间件：通用速率限制 ====================

@app.middleware("http")
async def rate_limit_middleware(request: Request, call_next):
    ip = request.client.host if request.client else "unknown"

    # Skip rate limit for static root path
    if request.url.path == "/":
        return await call_next(request)

    if not _check_general_rate(ip):
        return JSONResponse(
            status_code=429,
            content={
                "success": False,
                "error": "请求过于频繁，请稍后再试（每分钟最多 60 次请求）",
                "retry_after_seconds": 60,
            },
            headers={"Retry-After": "60"},
        )

    _record_general_call(ip)
    return await call_next(request)


# ==================== 全局中间件：Content-Disposition: inline ====================
# 腾讯云 SCF 默认域名会给所有响应注入 Content-Disposition: attachment，浏览器因此把
# /account 当成下载文件而不是渲染页面；代码里没有任何地方设置过这个头，属于平台层注入。
# 平台会把应用层设置的响应头透传（旁证：响应里的 Vary: Origin 来自本应用的 CORSMiddleware），
# 所以这里对所有响应显式声明 inline，用来前置/覆盖平台的 attachment。
#
# 为什么无条件设置：当前没有任何文件下载/导出路径，所有响应都应以 inline 展示。
# 将来若新增导出接口，把判断改成"文件下载类路径 + 上游已显式给出 attachment 时放行"，例如：
#   if (request.url.path in EXPORT_PATHS
#           and response.headers.get("content-disposition", "").lower().startswith("attachment")):
#       return response
# 其余情况一律 inline。headers[...] = 是覆盖语义，同一响应只会出现一个 Content-Disposition。
#
# 注册顺序：必须在 CORSMiddleware 之后注册。后注册的中间件更靠外层，本中间件因此位于
# CORS 之外——它在 CORS 已经写好响应头之后才执行，只追加自己这一个头，不会覆盖任何 CORS 头；
# 同时因为它在最外层，限流提前返回的 429 响应也带得上这个头。
@app.middleware("http")
async def inline_disposition_middleware(request: Request, call_next):
    response = await call_next(request)
    response.headers["Content-Disposition"] = "inline"
    return response


# ==================== 全局异常处理 ====================

@app.exception_handler(Exception)
async def global_exception_handler(request, exc):
    return JSONResponse(
        status_code=500,
        content={
            "success": False,
            "error": f"服务器内部错误：{str(exc)}",
            "detail": "请检查请求参数或联系管理员"
        }
    )


@app.exception_handler(HTTPException)
async def http_exception_handler(request, exc: HTTPException):
    return JSONResponse(
        status_code=exc.status_code,
        content={
            "success": False,
            "error": f"请求错误（{exc.status_code}）：{exc.detail}",
        }
    )


# 读取前端主页 biotriage.html 内容（模块加载时缓存）
INDEX_HTML_PATH = os.path.join(BASE_DIR, "biotriage.html")
try:
    with open(INDEX_HTML_PATH, "r", encoding="utf-8") as f:
        INDEX_HTML = f.read()
    print(f"[启动] 前端页面加载成功 ({len(INDEX_HTML)} 字符)")
except FileNotFoundError:
    INDEX_HTML = None
    print("[警告] 未找到 biotriage.html，根路径将返回 JSON")

# 账户页（界面文件由前端交付；缺失时 /account 降级回首页，不影响启动）
ACCOUNT_HTML_PATH = os.path.join(BASE_DIR, "account.html")

# 静态资源：仅在 assets/ 目录存在时挂载，缺失不影响 import
ASSETS_DIR = os.path.join(BASE_DIR, "assets")
if os.path.isdir(ASSETS_DIR):
    from fastapi.staticfiles import StaticFiles

    app.mount("/assets", StaticFiles(directory=ASSETS_DIR), name="assets")
    print(f"[启动] 静态资源已挂载: {ASSETS_DIR}")
else:
    print("[警告] 未找到 assets/ 目录，/assets 路径不挂载")

# ==================== API 接口 ====================

@app.get("/")
async def root():
    """
    根路径：返回前端页面（生产）或 API 状态（开发/无前端文件时）
    """
    if INDEX_HTML:
        return HTMLResponse(content=INDEX_HTML)
    return {
        "service": "证据评估系统 API v2.0",
        "status": "运行中",
        "features": ["本地知识库检索", "DeepSeek AI 增强分析", "四维矩阵评分"],
        "knowledge_base": {
            "probiotics": len(KNOWLEDGE_BASE.get("probiotics", [])),
            "metabolites": len(KNOWLEDGE_BASE.get("metabolites", []))
        }
    }


@app.get("/account")
async def account_page():
    """
    账户页：每次请求读取 account.html（便于界面单独更新）；
    文件缺失时 302 回首页，而不是 500。
    """
    try:
        with open(ACCOUNT_HTML_PATH, "r", encoding="utf-8") as f:
            return HTMLResponse(content=f.read())
    except FileNotFoundError:
        return RedirectResponse("/", status_code=302)


@app.get("/api/evaluate_tier")
async def evaluate_tier(query: str = Query(..., description="搜索关键词")):
    """证据等级评估接口 — 从本地知识库匹配"""
    result = search_knowledge(query)

    if result:
        return {
            "success": True,
            "query": query,
            "tier": result.get("evidence_level", "N/A"),
            "strain": result.get("name", ""),
            "metabolite": result.get("name", ""),
            "claim": result.get("summary", "")[:100],
            "category": result.get("category", ""),
            "source": "知识库匹配"
        }
    else:
        return {
            "success": True,
            "query": query,
            "tier": "L4",
            "strain": query,
            "metabolite": "",
            "claim": "",
            "category": "",
            "source": "默认评级（知识库未匹配）",
            "note": "该条目尚未收录，建议使用 AI 分析获取评估"
        }


@app.get("/api/evaluate_matrix")
async def evaluate_matrix(query: str = Query(..., description="搜索关键词")):
    """四维评分接口"""
    result = search_knowledge(query)

    if result and "scores" in result:
        scores = result["scores"]
        return {
            "success": True,
            "query": query,
            "strain": result.get("name", ""),
            "metabolite": result.get("name", ""),
            "category": result.get("category", ""),
            "matrix": {
                "正向": scores.get("effectiveness", 0) / 5,    # 归一化到 0-1
                "反向": scores.get("safety", 0) / 5,
                "耦合": scores.get("accessibility", 0) / 5,
                "测量深度": scores.get("evidence_strength", 0) / 5
            },
            "scores_raw": scores,
            "source": "知识库匹配"
        }
    elif result:
        return {
            "success": True,
            "query": query,
            "strain": result.get("name", ""),
            "metabolite": result.get("name", ""),
            "category": result.get("category", ""),
            "matrix": {"正向": 0, "反向": 0, "耦合": 0, "测量深度": 0},
            "scores_raw": {},
            "source": "知识库匹配（评分缺失）"
        }
    else:
        return {
            "success": True,
            "query": query,
            "strain": query,
            "metabolite": "",
            "category": "",
            "matrix": {"正向": 0, "反向": 0, "耦合": 0, "测量深度": 0},
            "scores_raw": {},
            "source": "默认评分（知识库未匹配）"
        }


@app.get("/api/experiment_advice")
async def experiment_advice(query: str = Query(..., description="搜索关键词")):
    """实验建议接口"""
    result = search_knowledge(query)

    common_advice = [
        "体外发酵实验：使用模拟结肠发酵系统，检测目标代谢物产量变化",
        "16S rRNA 基因测序：确认菌株在复杂菌群中的相对丰度",
        "靶向代谢组学（LC-MS/MS）：精确定量目标短链脂肪酸",
        "Caco-2 / IPEC-J2 细胞模型：评估代谢物对肠上皮屏障功能的影响",
        "动物模型验证：使用无菌小鼠定植菌株，检测肠道屏障指标"
    ]

    if result:
        evidence = result.get("evidence_level", "")
        category = result.get("category", "")

        if "Level 4" in evidence:
            specific_advice = [
                "该条目已达到 Level 4（确立证据），可作为猪用益生菌开发的候选菌株",
                "建议开展大规模田间试验验证其在不同猪群中的效果一致性",
                "可考虑商业化开发：菌剂制备工艺优化、稳定性评估、剂量标准化"
            ]
        elif "Level 3" in evidence or "Level 2b" in evidence:
            specific_advice = [
                "当前证据较强，但核心缺口是猪模型中的菌株特异性因果验证",
                "最高优先级：分离猪源菌株 + 断奶仔猪单菌定植实验（填补 Level 4 空白）",
                "补充猪肠道多隔室（肠腔/上皮/微环境）代谢物浓度同步测量",
                "验证核心代谢基因（如 scpA/scpB/scpC）在猪源菌株中的保守性"
            ]
        elif "Level 2" in evidence or "Level 2a" in evidence:
            specific_advice = [
                "当前为中度证据（Level 2），猪模型中已有间接验证但缺乏菌株特异性因果证据",
                "建议开展猪模型直接因果验证：单一代谢物干预 + 表观遗传标记测量",
                "设计跨隔室采样方案（肠腔内容物 + 上皮组织 + 微环境参数）",
                "考虑从菌株功能验证升级为合成微生态体系验证"
            ]
        elif "Level 1" in evidence:
            specific_advice = [
                "当前证据较弱（Level 1），仅有关联推断或跨物种外推",
                "优先从体外实验开始：代谢通路酶活验证、底物转化效率测定",
                "猪模型基线数据建立：该代谢物在猪肠道不同隔室的浓度范围",
                "使用同位素示踪法确认代谢物由目标菌株/通路产生"
            ]
        else:
            specific_advice = [
                "当前证据不足，建议开展探索性研究",
                "首先进行菌株全基因组测序，注释代谢相关基因簇",
                "通过共培养实验验证菌株是否能够产生预期代谢物",
                "参考已发表的系统证据映射文献，设计靶向代谢组学检测方案"
            ]

        return {
            "success": True,
            "query": query,
            "strain": result.get("name", ""),
            "category": category,
            "evidence_level": evidence,
            "advice": specific_advice + common_advice,
            "source": "知识库匹配"
        }
    else:
        return {
            "success": True,
            "query": query,
            "strain": query,
            "category": "",
            "evidence_level": "L4",
            "advice": [
                "该条目暂未收录，建议从基础实验开始验证",
                "进行菌株全基因组测序，挖掘代谢相关基因簇",
                "查阅该条目所属类群的已知代谢功能文献",
                "开展非靶向代谢组学，发现潜在的代谢产物",
                "可使用「AI 深度分析」功能获取基于现有文献的初步评估"
            ] + common_advice,
            "source": "默认建议（知识库未匹配）"
        }


@app.get("/api/ai_analyze")
async def ai_analyze(
    request: Request,
    query: str = Query(..., description="需要 AI 分析的关键词"),
    db: Session = Depends(get_db),
):
    """
    AI 深度分析接口 — DeepSeek 增强
    1. 先查本地知识库
    2. 无论是否命中，都调用 DeepSeek 进行增强分析
    3. 返回结构化的证据评估 JSON

    配额：匿名 AI_DAILY_QUOTA_ANON(默认 1) 次/IP/天；
          ORCID 登录 AI_DAILY_QUOTA_PER_USER(默认 5) 次/人/天。
    """
    # 按档位扣减配额（超额返回 429，不计数）；账户库不可用时退回进程内按 IP 计数
    user, allowed, quota = reserve_ai_quota(db, request)
    if not allowed:
        return JSONResponse(
            status_code=429,
            content={
                "detail": f"AI 分析已达到每日配额上限（{quota['tier']}：{quota['limit']} 次/天），请明天再试。",
                "success": False,
                "error": f"AI 分析已达到每日配额上限（{quota['tier']}：{quota['limit']} 次/天），请明天再试。",
                "tier": quota["tier"],
                "limit": quota["limit"],
                "used": quota["used"],
                "remaining": quota["remaining"],
                "resets_at": quota["resets_at"],
                "limit_per_day": quota["limit"],
            },
        )

    # Step 1: 查询本地知识库
    local_match = search_knowledge(query)

    # Step 2: 构建知识库上下文
    kb_context = build_kb_context()

    # Step 3: 调用 DeepSeek
    ai_result = analyze_with_deepseek(query, kb_context)

    # Step 4: 登录用户落一份评估历史（匿名不落库）
    record_evaluation(db, user, {"endpoint": "/api/ai_analyze", "query": query}, ai_result)

    # Step 5: 合并本地命中信息
    return {
        "success": True,
        "query": query,
        "ai_analysis": ai_result,
        "rate_limit": {
            "remaining": quota["remaining"],
            "limit_per_day": quota["limit"],
            "tier": quota["tier"],
            "limit": quota["limit"],
            "used": quota["used"],
            "resets_at": quota["resets_at"],
        },
        "local_match": {
            "found": local_match is not None,
            "name": local_match.get("name", "") if local_match else "",
            "name_en": local_match.get("name_en", "") if local_match else "",
            "evidence_level": local_match.get("evidence_level", "") if local_match else "",
            "category": local_match.get("category", "") if local_match else "",
            "scores": local_match.get("scores", {}) if local_match else {},
            "summary": (local_match.get("summary", "")[:300] + "...") if local_match else ""
        },
        "source": "DeepSeek AI + 本地知识库"
    }


@app.get("/api/rag_chat")
async def rag_chat(request: Request, q: str = Query(..., description="用户提问"),
                   domains: str = Query("", description="限定频道，逗号分隔，空=全站"),
                   db: Session = Depends(get_db)):
    """
    学术助手 RAG 问答接口
    1. 从 documents.json 语料检索 top_k 相关片段
    2. 注入 DeepSeek，返回带来源引用的回答
    限流：复用 AI 限流（每 IP 每天 10 次，防刷 DeepSeek 额度）
    """
    ip = request.client.host if request.client else "unknown"

    # 学术助手专用限流检查
    allowed, remaining = _check_rag_rate(ip)
    if not allowed:
        return JSONResponse(
            status_code=429,
            content={
                "success": False,
                "error": f"学术助手已达到每日限额（{_rag_rate_limit} 次/天）。请明天再试。",
                "remaining": 0,
                "limit_per_day": _rag_rate_limit,
            },
        )

    question = (q or "").strip()
    if not question:
        return JSONResponse(
            status_code=400,
            content={"success": False, "error": "问题不能为空"},
        )

    current_user = load_user(request, db)
    byok_key = user_api_key(current_user) if current_user else None

    domain_filter = [d.strip() for d in (domains or "").split(",") if d.strip()] or None
    from rag.cache import get as cache_get, make_key
    cache_key = make_key(question, domain_filter, _RAG_FINGERPRINT)
    cached = cache_get(cache_key)
    if cached:
        return {
            "success": True,
            "query": question,
            "answer": cached.get("answer", ""),
            "sources": cached.get("sources", []),
            "retrieved": cached.get("retrieved", 0),
            "cached": True,
            "byok": bool(byok_key),
            "domains": domain_filter or "all",
            "rate_limit": {"remaining": remaining, "limit_per_day": _rag_rate_limit},
        }
    chunks = _retrieve_chunks(question, top_k=6, domains=domain_filter)

    # 语料无匹配：直接返回"暂无相关资料"，不调用 DeepSeek（不消耗额度）
    if not chunks:
        no_hit = "暂无相关资料" if _is_chinese(question) else "No relevant material found."
        return {
            "success": True,
            "query": question,
            "answer": no_hit,
            "sources": [],
            "retrieved": 0,
            "rate_limit": {"remaining": remaining, "limit_per_day": _rag_rate_limit},
        }

    if not byok_key:
        _record_rag_call(ip)
    answer, sources = rag_answer(question, chunks, api_key=byok_key)
    try:
        from rag.cache import put as cache_put
        cache_put(cache_key, question, domain_filter, answer, sources, _RAG_FINGERPRINT, len(chunks))
    except Exception as e:
        print(f"[RAG] 缓存写入跳过: {e}")

    return {
        "success": True,
        "query": question,
        "answer": answer,
        "sources": sources,
        "retrieved": len(chunks),
        "cached": False,
        "byok": bool(byok_key),
        "domains": domain_filter or "all",
        "rate_limit": {
            "remaining": remaining - 1,
            "limit_per_day": _rag_rate_limit,
        },
    }


# ==================== 公开只读文献检索 /api/search ====================
SEARCH_DATA_DIR = os.path.join(BASE_DIR, "search-data")
_SEARCH_DOCS = None


def _load_search_docs():
    """随包发布的 search-data/part-*.json（scripts/build_search_index.py 的产物）。"""
    global _SEARCH_DOCS
    if _SEARCH_DOCS is not None:
        return _SEARCH_DOCS
    docs = []
    try:
        for name in sorted(os.listdir(SEARCH_DATA_DIR)):
            if name.startswith("part-") and name.endswith(".json"):
                with open(os.path.join(SEARCH_DATA_DIR, name), encoding="utf-8") as f:
                    docs.extend(json.load(f))
    except OSError:
        pass
    _SEARCH_DOCS = docs
    print(f"[search] index loaded: {len(docs)} docs from {SEARCH_DATA_DIR}")
    return docs


@app.get("/api/search")
async def api_search(
    request: Request,
    q: str = Query(..., min_length=1, max_length=200, description="query terms (all must match)"),
    domain: str = Query("", max_length=64, description="optional domain filter"),
    source: str = Query("", max_length=32, description="aella | biortriage | evidence"),
    limit: int = Query(20, ge=1, le=50),
):
    """公开只读检索：不需要账号、不调用 LLM、不写数据库（全局 60 次/分钟/IP 限流）。"""
    docs = _load_search_docs()
    if not docs:
        return JSONResponse(status_code=503, content={"detail": "search index not available"})
    terms = [x for x in q.lower().split() if x][:8]
    if not terms:
        return JSONResponse(status_code=400, content={"detail": "query is empty"})
    scored = []
    for d in docs:
        if domain and d.get("d") != domain:
            continue
        if source and d.get("s") != source:
            continue
        title = str(d.get("t") or "").lower()
        body = (str(d.get("a") or "") + " " + str(d.get("g") or "")).lower()
        score = 0
        ok = True
        for term in terms:
            in_t = term in title
            in_b = term in body
            if not in_t and not in_b:
                ok = False
                break
            if in_t:
                score += 5
            if in_b:
                score += 1
        if ok:
            scored.append((score, d))
    scored.sort(key=lambda item: (item[0], str(item[1].get("y") or "")), reverse=True)
    results = [{
        "id": d.get("i") or "", "title": d.get("t") or "", "year": d.get("y") or "",
        "domain": d.get("d") or "", "journal": d.get("g") or "", "snippet": d.get("a") or "",
        "source": d.get("s") or "", "url": d.get("u") or "",
    } for _, d in scored[:limit]]
    origin = request.headers.get("origin") or ""
    headers = {"Access-Control-Allow-Origin": "*"} if origin and origin not in ALLOWED_ORIGINS else {}
    return JSONResponse({
        "query": q, "total": len(scored), "returned": len(results),
        "domain": domain or None, "source": source or None, "results": results,
    }, headers=headers)


@app.get("/api/knowledge_base")
async def list_knowledge_base(
    category: Optional[str] = Query(None, description="筛选类别: probiotics / metabolites")
):
    """列出知识库所有条目"""
    if category and category in KNOWLEDGE_BASE:
        return {
            "success": True,
            "category": category,
            "count": len(KNOWLEDGE_BASE[category]),
            "items": [
                {
                    "name": item["name"],
                    "name_en": item.get("name_en", ""),
                    "evidence_level": item.get("evidence_level", ""),
                    "scores": item.get("scores", {})
                }
                for item in KNOWLEDGE_BASE[category]
            ]
        }
    return {
        "success": True,
        "total_probiotics": len(KNOWLEDGE_BASE.get("probiotics", [])),
        "total_metabolites": len(KNOWLEDGE_BASE.get("metabolites", [])),
        "categories": ["probiotics", "metabolites"]
    }


@app.get("/api/doi_abstract")
async def doi_abstract(doi: str = Query(..., description="论文 DOI 号")):
    """DOI 摘要接口 — 对接 CrossRef API（免费，无需 Key）"""
    import requests as req

    # Clean DOI input
    doi = doi.strip()
    if doi.startswith("https://doi.org/"):
        doi = doi.replace("https://doi.org/", "")
    if doi.startswith("http://doi.org/"):
        doi = doi.replace("http://doi.org/", "")

    crossref_url = f"https://api.crossref.org/works/{doi}"
    try:
        resp = req.get(crossref_url, headers={"User-Agent": "EvidenceApp/2.0 (mailto:research@example.com)"}, timeout=10)
        if resp.status_code != 200:
            return {"success": False, "doi": doi, "error": f"CrossRef returned HTTP {resp.status_code}"}

        data = resp.json()
        msg = data.get("message", {})

        # Extract metadata
        title = (msg.get("title") or [""])[0] if msg.get("title") else ""
        abstract_raw = msg.get("abstract", "")
        # Clean HTML tags from abstract
        import re
        abstract = re.sub(r"<[^>]+>", "", abstract_raw) if abstract_raw else ""
        abstract = abstract.replace("&lt;", "<").replace("&gt;", ">").replace("&amp;", "&")

        # Authors
        authors = []
        for au in msg.get("author", [])[:10]:
            family = au.get("family", "")
            given = au.get("given", "")
            if family:
                authors.append(f"{family} {given}".strip())

        # Journal info
        journal = ""
        container = msg.get("container-title") or [""]
        if isinstance(container, list) and container:
            journal = container[0]
        pub_year = msg.get("created", {}).get("date-parts", [[None]])[0][0]
        publisher = msg.get("publisher", "")

        return {
            "success": True,
            "doi": doi,
            "title": title,
            "abstract": abstract[:1500] if abstract else "(No abstract available from CrossRef)",
            "authors": authors,
            "first_author": authors[0] if authors else "",
            "journal": journal or publisher,
            "year": pub_year,
            "publisher": publisher,
            "url": f"https://doi.org/{doi}",
            "source": "CrossRef API",
        }
    except Exception as e:
        # Fallback: try PubMed E-utilities as secondary source
        try:
            pubmed_url = f"https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi?db=pubmed&term={doi}[doi]&retmode=json"
            pr = req.get(pubmed_url, timeout=10)
            idlist = pr.json().get("esearchresult", {}).get("idlist", [])
            if idlist:
                pmid = idlist[0]
                efetch_url = f"https://eutils.ncbi.nlm.nih.gov/entrez/eutils/efetch.fcgi?db=pubmed&id={pmid}&retmode=xml&rettype=abstract"
                import xml.etree.ElementTree as ET
                er = req.get(efetch_url, timeout=10)
                root = ET.fromstring(er.content)
                article = root.find(".//PubmedArticle//Article")
                if article is not None:
                    title_elem = article.find(".//ArticleTitle")
                    title = "".join(title_elem.itertext()) if title_elem is not None else ""
                    abst_elem = article.find(".//Abstract/AbstractText")
                    abstract = "".join(abst_elem.itertext()) if abst_elem is not None else ""
                    jn_elem = article.find(".//Journal/Title")
                    journal = jn_elem.text if jn_elem is not None else ""
                    return {
                        "success": True, "doi": doi,
                        "title": title, "abstract": abstract[:1500],
                        "journal": journal, "url": f"https://doi.org/{doi}",
                        "source": "PubMed E-utilities (CrossRef fallback)",
                    }
        except Exception:
            pass

        return {
            "success": False, "doi": doi,
            "error": f"Failed to resolve DOI via CrossRef or PubMed: {str(e)}",
        }


# ==================== 启动入口 ====================
if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8000)
