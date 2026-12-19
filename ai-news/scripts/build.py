#!/usr/bin/env python3
"""
构建脚本：编排爬虫 → AI 评估 → 生成前端数据
在 GitHub Actions 中按顺序执行，产出 gh-pages 部署所需文件
"""

import json
import os
import re
import sys
import shutil
import time
from datetime import datetime, date, timedelta
from email.utils import format_datetime

import requests

# ==================== 配置 ====================

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = os.path.join(PROJECT_ROOT, "data")
SRC_DIR = os.path.join(PROJECT_ROOT, "src")
BUILD_DIR = os.path.join(PROJECT_ROOT, "_site")

RAW_ARTICLES_FILE = os.path.join(DATA_DIR, "raw_articles.json")
SCORED_ARTICLES_FILE = os.path.join(DATA_DIR, "scored_articles.json")
NEWS_JSON_FILE = os.path.join(DATA_DIR, "news.json")

# 统一补热度的请求头（Semantic Scholar）
HEADERS = {"User-Agent": "AcademicLiteratureCrawler/1.0 (mailto:research@example.com)"}

# 父级分组（与 crawler.py 保持一致）
NODE_GROUPS = {
    "SCFAs": ["Butyrate", "Propionate", "Acetate", "Branched SCFAs"],
    "Vitamin B Family": ["Vitamin B12", "Folate/B9", "Riboflavin/B2", "Biotin/B7",
                          "B-Vitamins (B1/B3/B5/B6)"],
    "Fat-Soluble Vitamins": ["Vitamin A/Retinoic Acid", "Vitamin D"],
    "Gut Strains": ["Phascolarctobacterium", "Lactobacillus", "Bifidobacterium",
                    "Bacteroides", "Clostridium", "Prevotella",
                    "Akkermansia", "Faecalibacterium"],
}


def add_parent_nodes(nodes: list[str]) -> list[str]:
    """给定细粒度节点列表，自动补入父级分组标签"""
    expanded = list(nodes)
    for parent, children in NODE_GROUPS.items():
        if any(child in nodes for child in children) and parent not in expanded:
            expanded.append(parent)
    return expanded
KNOWLEDGE_BASE_FILE = os.path.join(DATA_DIR, "knowledge_base.json")


def is_duplicate(new_title: str, existing: list[dict]) -> bool:
    """Check if a new paper duplicates an existing entry (by title similarity)"""
    new_key = "".join(c.lower() for c in new_title if c.isalnum())[:80]
    for entry in existing:
        exist_key = "".join(c.lower() for c in entry.get("title", "") if c.isalnum())[:80]
        if new_key == exist_key:
            return True
        # Also check for high substring overlap
        if len(new_key) > 40 and len(exist_key) > 40:
            shorter = min(new_key, exist_key, key=len)
            longer = max(new_key, exist_key, key=len)
            if shorter in longer:
                return True
    return False


# ==================== 构建逻辑 ====================

def load_json(filepath: str) -> dict | list:
    """Safely load a JSON file"""
    if not os.path.exists(filepath):
        print(f"  WARNING: file not found: {filepath}")
        return {}
    with open(filepath, "r", encoding="utf-8") as f:
        return json.load(f)


def build_news_data(scored_articles: list[dict]) -> list[dict]:
    """
    Flatten nested evaluation structure -> frontend-friendly flat fields
    Exclude papers marked should_include=false by the evaluator
    Supports BOTH old field names (effectiveness/safety/coupling/measurement_depth 0-5)
    and new unified field names (forward_pathway/reverse_pathway/coupling_depth/measurement_depth with 0-4/0-2).
    """
    papers = []
    for art in scored_articles:
        ev = art.get("evaluation", art.get("scores", {}))
        if ev.get("should_include") is False:
            continue
        nodes = ev.get("nodes", art.get("nodes", []))
        if not nodes or nodes == ["Unclassified"]:
            continue

        # Resolve field names: new unified names take precedence, fall back to old names
        fwd = ev.get("forward_pathway", ev.get("effectiveness", 0))
        rev = ev.get("reverse_pathway", ev.get("safety", 0))
        coup = ev.get("coupling_depth", ev.get("coupling", 0))
        depth = ev.get("measurement_depth", 0)  # new: 0-2; old: 0-5

        papers.append({
            "id": art.get("id", ""),
            "title": art.get("title", ""),
            "url": art.get("url", ""),
            "abstract": art.get("abstract", "")[:500],
            "journal": art.get("journal", art.get("source", "")),
            "doi": art.get("doi", ""),
            "pmid": art.get("pmid", ""),
            "firstAuthor": art.get("first_author", ""),
            "pubDate": art.get("pub_date", ""),
            "links": art.get("links", []),
            "source": art.get("source", ""),
            "heat": int(art.get("heat") or 0),
            # Evidence framework — unified names
            "evidenceLevel": ev.get("evidence_level", "L1a"),
            "evidenceJustification": ev.get("evidence_justification", ""),
            "forwardPathway": fwd,
            "reversePathway": rev,
            "couplingDepth": coup,
            "measurementDepth": depth,
            "totalScore": ev.get("total_score", 0),
            # Legacy compatibility aliases
            "effectiveness": fwd,
            "safety": rev,
            "coupling": coup,
            # Justifications
            "forwardJustification": ev.get("forward_justification", ""),
            "reverseJustification": ev.get("reverse_justification", ""),
            # Compartment tracking (new)
            "compartmentsCovered": ev.get("compartments_covered", []),
            # Framework alignment (new)
            "frameworkAlignment": ev.get("framework_alignment", ""),
            # Priority (new, from evaluator)
            "researchPriority": ev.get("research_priority", "N/A"),
            # Other
            "journalQuality": ev.get("journal_quality", "unknown"),
            "modelSystem": ev.get("model_system", ""),
            "porcineRelevant": ev.get("porcine_relevant", False),
            "keyLimitation": ev.get("key_limitation", ""),
            "nodes": ev.get("nodes", art.get("nodes", [])),
            "summary": ev.get("summary", ""),
            "evalMethod": ev.get("eval_method", "local"),
            "evalModel": ev.get("eval_model", ""),
        })

    level_order = {"L4": 9, "L3.5": 8, "L3": 7, "L2b": 6, "L2a": 5, "L1b": 4, "L1a": 3, "L1": 2, "L0": 1}
    papers.sort(key=lambda p: (
        -level_order.get(p["evidenceLevel"], 1),
        -p["totalScore"],
    ))
    return papers


# ==================== 每日精选（大漏斗下的小漏斗）====================

DAILY_FILTER = {
    "name": "literature_daily",
    "min_heat": 1,
}

# ==================== AIHOT 移植（路线 B）新增配置 ====================
# 站点公开基址（用于 feed.xml 的 <link>，可被 CI/环境覆盖）
SITE_BASE_URL = os.environ.get("SITE_BASE_URL", "https://haonl-7.github.io/bioTriage")
# 日报编排：当日最高证据 Top-N（与既有热度精选并行，作为证据编辑榜）
DAILY_TOP_N = int(os.environ.get("DAILY_TOP_N", "10"))
# 周报聚合窗口与 Top-N
WEEKLY_WINDOW_DAYS = int(os.environ.get("WEEKLY_WINDOW_DAYS", "7"))
WEEKLY_TOP_N = int(os.environ.get("WEEKLY_TOP_N", "20"))


def _is_kb(p: dict) -> bool:
    return p.get("source") == "knowledge_base" or p.get("type") == "knowledge_base"


def _heat(p: dict) -> int:
    try:
        return int(p.get("heat") or 0)
    except (TypeError, ValueError):
        return 0


def _score(p: dict) -> float:
    try:
        return float(p.get("totalScore") or 0)
    except (TypeError, ValueError):
        return 0.0


def _parse_date(s: str):
    """把各源不一致的日期字符串归一化为 date；无法解析返回 None。

    支持：ISO(2024-01-15) / PubMed(2024-Jan-01) / 年月(2024-01) / 年份(2024) / RFC2822(bioRxiv·arXiv)。
    """
    if not s:
        return None
    s = str(s).strip()
    m = re.match(r"(\d{4})-(\d{1,2})-(\d{1,2})\b", s)
    if m:
        try:
            return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except ValueError:
            pass
    m = re.match(r"(\d{4})-([A-Za-z]{3,9})-(\d{1,2})", s)
    if m:
        try:
            month = datetime.strptime(m.group(2)[:3], "%b").month
            return date(int(m.group(1)), month, int(m.group(3)))
        except (ValueError, AttributeError):
            pass
    m = re.match(r"(\d{4})-(\d{1,2})\b", s)
    if m:
        return date(int(m.group(1)), int(m.group(2)), 1)
    m = re.match(r"(19|20)\d{2}", s)
    if m:
        return date(int(m.group(0)), 1, 1)
    try:
        from email.utils import parsedate_to_datetime
        return parsedate_to_datetime(s).date()
    except Exception:
        pass
    return None


def _age_days(p: dict):
    """发表至今的天数；无日期返回 None。"""
    d = _parse_date(p.get("pubDate") or p.get("pub_date") or "")
    if not d:
        return None
    return max(0, (datetime.now().date() - d).days)


def _citation_rate(p: dict) -> float:
    """平均引用 = 引用数 / 发表月数（不足 1 个月按 1 个月算，避免刚发表被夸大）。"""
    age = _age_days(p)
    if age is None:
        return 0.0
    months = max(age / 30.0, 1.0)
    return _heat(p) / months


def _recency_tier(p: dict) -> int:
    """时效分档（日报排序第一键）：越新越小，无日期排最后。"""
    age = _age_days(p)
    if age is None:
        return 99
    if age <= 30:
        return 0
    if age <= 90:
        return 1
    if age <= 180:
        return 2
    if age <= 365:
        return 3
    return 4


def _extract_doi(url: str) -> str:
    """从 bioRxiv/DOI 链接提取 DOI（去掉版本号 vN）。"""
    if not url:
        return ""
    m = re.search(r"10\.\d{4,9}/[^\s\"'<>]+", url)
    if not m:
        return ""
    return re.sub(r"v\d+$", "", m.group(0).rstrip(".,;"))


def _extract_arxiv_id(p: dict) -> str:
    for l in p.get("links", []):
        if (l.get("type") or "").lower() == "arxiv":
            return re.sub(r"v\d+$", "", (l.get("url") or "").split("/abs/")[-1])
    return ""


def _chunks(seq, n):
    for i in range(0, len(seq), n):
        yield seq[i:i + n]


def _enrich_heat(papers: list[dict]) -> None:
    """小漏斗内部：用 Semantic Scholar 批量接口补全缺失的原站热度（引用数）。

    对 heat 缺失/为 0 的新文献，按 DOI → PMID → arXiv 构造批量查询，把引用数写回 heat。
    爬虫阶段未原生返回热度的源（PubMed/bioRxiv/arXiv）由此得到统一热度信号。
    best-effort：查不到就保持 0。
    """
    if not papers:
        return

    by_doi, by_pmid, by_arxiv = {}, {}, {}
    for p in papers:
        if _is_kb(p) or _heat(p) > 0:
            continue

        doi = (p.get("doi") or "").strip().lower()
        if not doi:  # bioRxiv 等 DOI 未落库：从 URL/链接提取
            doi = _extract_doi(p.get("url") or "").lower()
            if not doi:
                for l in p.get("links", []):
                    doi = _extract_doi(l.get("url") or "").lower()
                    if doi:
                        break
        if doi:
            by_doi[doi] = p
            continue

        pmid = str(p.get("pmid") or "").strip()
        if pmid and pmid.isdigit():
            by_pmid[pmid] = p
            continue

        arxiv_id = _extract_arxiv_id(p)
        if arxiv_id:
            by_arxiv[arxiv_id] = p

    ids = ([f"DOI:{d}" for d in by_doi]
           + [f"PMID:{pm}" for pm in by_pmid]
           + [f"ARXIV:{a}" for a in by_arxiv])
    if not ids:
        return

    enriched = 0
    for chunk in _chunks(ids, 500):
        for attempt in range(3):
            try:
                resp = requests.post(
                    "https://api.semanticscholar.org/graph/v1/paper/batch",
                    params={"fields": "citationCount,externalIds"},
                    json={"ids": chunk},
                    headers=HEADERS,
                    timeout=30,
                )
                if resp.status_code == 429:
                    time.sleep(6 * (attempt + 1))
                    continue
                resp.raise_for_status()
                data = resp.json()
                if not isinstance(data, list):
                    break
                for item in data:
                    cc = int(item.get("citationCount") or 0)
                    if cc <= 0:
                        continue
                    ext = item.get("externalIds") or {}
                    rd = (ext.get("DOI") or "").strip().lower()
                    rp = str(ext.get("PubMed") or "").strip()
                    ra = (ext.get("ArXiv") or "").strip()
                    target = None
                    if rd and rd in by_doi:
                        target = by_doi[rd]
                    elif rp and rp in by_pmid:
                        target = by_pmid[rp]
                    elif ra and ra in by_arxiv:
                        target = by_arxiv[ra]
                    if target is not None:
                        target["heat"] = cc
                        enriched += 1
                break
            except Exception as e:
                print(f"    Semantic Scholar heat enrich error (attempt {attempt + 1}): {e}")
                time.sleep(2)
    print(f"    Heat enrich: {enriched} papers filled via Semantic Scholar")


def _openalex_lookup(field: str, values: list[str], target_map: dict) -> int:
    """OpenAlex 批量查询（DOI/PMID），把 cited_by_count 写回 target_map 里对应文献的 heat。"""
    url = "https://api.openalex.org/works"
    params = {
        "filter": f"{field}:" + "|".join(values),
        "select": "ids,cited_by_count",
        "per-page": 25,
        "mailto": "research@example.com",
    }
    for attempt in range(3):
        try:
            resp = requests.get(url, params=params, headers=HEADERS, timeout=30)
            if resp.status_code == 429:
                time.sleep(4 * (attempt + 1))
                continue
            resp.raise_for_status()
            filled = 0
            for w in resp.json().get("results", []):
                cc = int(w.get("cited_by_count") or 0)
                if cc <= 0:
                    continue
                ids = w.get("ids") or {}
                doi = (ids.get("doi") or "").replace("https://doi.org/", "").strip().lower()
                pmid = str(ids.get("pmid") or "").strip()
                target = None
                if field == "doi" and doi in target_map:
                    target = target_map[doi]
                elif field == "pmid" and pmid in target_map:
                    target = target_map[pmid]
                if target is not None and _heat(target) == 0:
                    target["heat"] = cc
                    filled += 1
            return filled
        except Exception as e:
            print(f"    OpenAlex lookup error ({field}, attempt {attempt + 1}): {e}")
            time.sleep(2)
    return 0


def _enrich_heat_openalex(papers: list[dict]) -> None:
    """小漏斗内部：用 OpenAlex（免费无 key，含预印本）补全缺失的引用数。

    对 heat 缺失/为 0 的新文献，按 DOI → PMID 批量查询 cited_by_count 写回 heat。
    作为 Semantic Scholar 之前的首选来源，之后 Semantic Scholar 兜底 arXiv 等漏网之鱼。
    """
    if not papers:
        return

    by_doi, by_pmid = {}, {}
    for p in papers:
        if _is_kb(p) or _heat(p) > 0:
            continue
        doi = (p.get("doi") or "").strip().lower()
        if not doi:
            doi = _extract_doi(p.get("url") or "").lower()
            if not doi:
                for l in p.get("links", []):
                    doi = _extract_doi(l.get("url") or "").lower()
                    if doi:
                        break
        if doi:
            by_doi[doi] = p
            continue
        pmid = str(p.get("pmid") or "").strip()
        if pmid and pmid.isdigit():
            by_pmid[pmid] = p

    enriched = 0
    for chunk in _chunks(list(by_doi.keys()), 20):
        enriched += _openalex_lookup("doi", chunk, by_doi)
    for chunk in _chunks(list(by_pmid.keys()), 20):
        enriched += _openalex_lookup("pmid", chunk, by_pmid)
    print(f"    OpenAlex heat enrich: {enriched} papers filled via OpenAlex")


def select_daily_featured(papers: list[dict]) -> list[dict]:
    """每日精选 = 证据监测器语料（大漏斗）之上的独立筛选层（小漏斗）。

    与主频道筛选（证据等级 / 期刊 / 节点匹配）完全解耦：
    - 只应用每日精选自己的条件：原站热度门槛（heat >= min_heat）
    - 排除知识库条目（策展语料不属于"每日新文献"）
    排序口径：优先最新发表（时效分档），再按平均引用（引用/月）降序，最后总分降序。
    不设数量上限。
    """
    featured = [
        p for p in papers
        if not _is_kb(p) and _heat(p) >= DAILY_FILTER["min_heat"]
    ]
    featured.sort(key=lambda p: (_recency_tier(p), -_citation_rate(p), -_heat(p), -_score(p)))
    return featured


# ==================== 事件归并（AIHOT：同一论文多来源合成一条）====================

def _canonical_key(p: dict):
    """同一论文的归并主键：DOI → PMID → 归一化标题。"""
    doi = (p.get("doi") or "").strip().lower()
    if doi:
        return ("doi", doi)
    pmid = str(p.get("pmid") or "").strip()
    if pmid and pmid.isdigit():
        return ("pmid", pmid)
    title = "".join(c.lower() for c in (p.get("title") or "") if c.isalnum())[:80]
    return ("title", title)


def _source_rank(p: dict) -> int:
    """来源优先级：已发表（有 PMID/DOI）高于预印本，用于挑事件主条目。"""
    if p.get("pmid"):
        return 5
    if p.get("doi"):
        return 4
    s = (p.get("source") or "").lower()
    if "semantic" in s:
        return 3
    if "biorxiv" in s:
        return 2
    if "arxiv" in s:
        return 1
    return 2


def merge_multi_source_events(papers: list[dict]) -> list[dict]:
    """事件归并：把同一篇论文的 PubMed/bioRxiv/Europe PMC/Semantic Scholar/arXiv
    多来源版本合成一条事件，保留最佳来源 + 合并多备份链接 + 取最高热度/证据。

    判定依据：DOI 相同，或 PMID 相同，或归一化标题一致。
    """
    if not papers:
        return []
    groups: dict[tuple, list[dict]] = {}
    order: list[tuple] = []
    for p in papers:
        k = _canonical_key(p)
        if k not in groups:
            groups[k] = []
            order.append(k)
        groups[k].append(p)

    merged: list[dict] = []
    for k in order:
        group = groups[k]
        if len(group) == 1:
            merged.append(group[0])
            continue

        primary = max(group, key=lambda p: (_source_rank(p), _score(p), _heat(p)))
        best_ev = max(group, key=lambda p: (_score(p), _heat(p)))

        # 合并多备份链接（按 url 去重）
        links = []
        seen_urls = set()
        for p in group:
            for l in p.get("links", []):
                u = (l.get("url") or "").strip()
                if u and u not in seen_urls:
                    seen_urls.add(u)
                    links.append(l)

        # 来源清单（保留溯源）
        sources = []
        for p in group:
            s = p.get("source", "")
            if s and s not in sources:
                sources.append(s)

        out = dict(primary)
        out["links"] = links
        out["sources"] = sources
        out["source"] = primary.get("source", "")
        out["heat"] = max(_heat(p) for p in group)
        out["abstract"] = max(((p.get("abstract") or "") for p in group), key=len)
        # 取组内最高证据（等级 + 分数）
        for f in ["evidenceLevel", "evidenceJustification", "forwardPathway", "reversePathway",
                  "couplingDepth", "measurementDepth", "totalScore", "summary",
                  "forwardJustification", "reverseJustification", "journalQuality",
                  "modelSystem", "porcineRelevant", "keyLimitation", "researchPriority",
                  "frameworkAlignment", "compartmentsCovered"]:
            v = best_ev.get(f)
            if v not in (None, "", []):
                out[f] = v
        out["mergedSources"] = len(group)
        merged.append(out)
    return merged


def _level_rank(level: str) -> int:
    return {"L4": 9, "L3.5": 8, "L3": 7, "L2b": 6, "L2a": 5,
            "L1b": 4, "L1a": 3, "L1": 2, "L0": 1}.get(level, 2)


def select_daily_evidence_top(papers: list[dict], n: int = None) -> list[dict]:
    """日报编排的「当日最高证据 Top-N」：证据等级 → 总分 → 热度。
    与 select_daily_featured（热度门槛 + 时效 + 引用率）并行，作为日报的编辑精选口径。
    """
    n = n or DAILY_TOP_N
    cands = [p for p in papers if not _is_kb(p)]
    cands.sort(key=lambda p: (-_level_rank(p.get("evidenceLevel", "L1a")), -_score(p), -_heat(p)))
    return cands[:n]


def select_weekly(papers: list[dict]) -> dict:
    """周报聚合：过去 WEEKLY_WINDOW_DAYS 天内的文献，按证据等级 → 总分 → 热度编排 Top-N。
    若近期文献过少（<3）则回退到全语料，避免空周报。
    """
    cands = [p for p in papers if not _is_kb(p)]
    recent = [p for p in cands if (_age_days(p) is not None and _age_days(p) <= WEEKLY_WINDOW_DAYS)]
    pool = recent if len(recent) >= 3 else cands
    pool.sort(key=lambda p: (-_level_rank(p.get("evidenceLevel", "L1a")), -_score(p), -_heat(p)))
    top = pool[:WEEKLY_TOP_N]
    today = datetime.now().date()
    return {
        "window_days": WEEKLY_WINDOW_DAYS,
        "week_start": (today - timedelta(days=WEEKLY_WINDOW_DAYS)).isoformat(),
        "week_end": today.isoformat(),
        "order": [p["id"] for p in top],
        "count": len(top),
        "top_n": WEEKLY_TOP_N,
        "fell_back_to_all": len(recent) < 3,
    }


def build_stats(papers: list[dict], eval_stats: dict) -> dict:
    """Generate stats from paper list, using unified field names"""
    now = datetime.now()
    node_counter = {}
    journal_counter = {}
    level_counter = {}
    total_fwd = total_rev = total_coup = total_dep = 0

    for p in papers:
        for node in p.get("nodes", []):
            node_counter[node] = node_counter.get(node, 0) + 1
        jn = p.get("journal", "Unknown")
        journal_counter[jn] = journal_counter.get(jn, 0) + 1
        lv = p.get("evidenceLevel", "L1a")
        level_counter[lv] = level_counter.get(lv, 0) + 1
        total_fwd += p.get("forwardPathway", p.get("effectiveness", 0))
        total_rev += p.get("reversePathway", p.get("safety", 0))
        total_coup += p.get("couplingDepth", p.get("coupling", 0))
        total_dep += p.get("measurementDepth", 0)

    n = max(len(papers), 1)
    return {
        "updated_at": now.isoformat(),
        "updated_at_human": now.strftime("%Y-%m-%d %H:%M"),
        "total_papers": len(papers),
        "avg_forward_pathway": round(total_fwd / n, 1),
        "avg_reverse_pathway": round(total_rev / n, 1),
        "avg_coupling_depth": round(total_coup / n, 1),
        "avg_measurement_depth": round(total_dep / n, 1),
        # Legacy keys
        "avg_effectiveness": round(total_fwd / n, 1),
        "avg_safety": round(total_rev / n, 1),
        "avg_coupling": round(total_coup / n, 1),
        "avg_forward": round(total_fwd / n, 1),
        "avg_reverse": round(total_rev / n, 1),
        "evidence_levels": level_counter,
        "node_distribution": node_counter,
        "journal_distribution": journal_counter,
        "eval_methods": eval_stats,
    }


def create_build_dir():
    """创建构建输出目录。BioTriage 首页在根目录，Evidence Monitor 在 /evidence/ 子目录。"""
    if os.path.exists(BUILD_DIR):
        shutil.rmtree(BUILD_DIR)
    os.makedirs(BUILD_DIR, exist_ok=True)
    # Evidence monitor goes to /evidence/
    evidence_dir = os.path.join(BUILD_DIR, "evidence")
    os.makedirs(evidence_dir, exist_ok=True)
    return evidence_dir


def copy_frontend_files(evidence_dir: str):
    """复制前端文件到 /evidence/ 构建目录"""
    src_path = SRC_DIR

    for filename in os.listdir(src_path):
        src_file = os.path.join(src_path, filename)
        dst_file = os.path.join(evidence_dir, filename)
        if os.path.isfile(src_file):
            shutil.copy2(src_file, dst_file)

    print(f"  Copied frontend files to {evidence_dir}")


def write_news_json(news_list: list[dict], stats: dict, evidence_dir: str):
    """将新闻数据和统计写入 /evidence/ 构建目录"""
    # 独立小漏斗：在完整语料（大漏斗）上应用每日精选的独立筛选条件
    featured = select_daily_featured(news_list)
    featured_ids = {p["id"] for p in featured}
    for p in news_list:
        p["featured"] = p.get("id") in featured_ids

    # AIHOT 移植：日报证据榜 + 周报聚合
    evidence_top = select_daily_evidence_top(news_list)
    weekly = select_weekly(news_list)

    payload = {
        "stats": stats,
        "papers": news_list,
        "daily": {
            "criteria": DAILY_FILTER,
            "order": [p["id"] for p in featured],
            "count": len(featured),
            "evidence_top": [p["id"] for p in evidence_top],
            "evidence_top_count": len(evidence_top),
            "top_n": DAILY_TOP_N,
        },
        "weekly": weekly,
    }

    # 写入 /evidence/data/news.json（供 gh-pages 部署）
    build_data_dir = os.path.join(evidence_dir, "data")
    os.makedirs(build_data_dir, exist_ok=True)
    news_json_path = os.path.join(build_data_dir, "news.json")
    with open(news_json_path, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)

    # 同时写入 data 目录（备用）
    with open(NEWS_JSON_FILE, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)

    file_size = os.path.getsize(news_json_path)
    print(f"  Generated /evidence/data/news.json ({file_size / 1024:.1f} KB)")

    # 写入统计文件
    stats_path = os.path.join(DATA_DIR, "stats.json")
    with open(stats_path, "w", encoding="utf-8") as f:
        json.dump(stats, f, ensure_ascii=False, indent=2)


# ==================== 公开层：feed.xml + /api/v1/ 静态 JSON（AIHOT 公开出口）====================

def _rfc822_from_date(d: date) -> str:
    return format_datetime(datetime(d.year, d.month, d.day, 0, 0, 0))


def build_feed_xml(papers: list[dict]) -> str:
    """把每日精选（featured）导出为 RSS 2.0 feed。"""
    import xml.sax.saxutils as sx

    featured = select_daily_featured(papers)
    # 热度补全未跑通（离线/失败）时，回退到证据榜，避免空 feed
    if not featured:
        featured = select_daily_evidence_top(papers)
    items = []
    for p in featured:
        title = sx.escape(p.get("title") or "")
        link = sx.escape(p.get("url") or "")
        guid = sx.escape(p.get("doi") or p.get("url") or "")
        desc = sx.escape((p.get("abstract") or "")[:500])
        d = _parse_date(p.get("pubDate") or p.get("pub_date") or "")
        pub = _rfc822_from_date(d) if d else ""
        lv = sx.escape(p.get("evidenceLevel", ""))
        items.append(
            "  <item>\n"
            f"    <title>{title}</title>\n"
            f"    <link>{link}</link>\n"
            f'    <guid isPermaLink="false">{guid}</guid>\n'
            f"    <pubDate>{pub}</pubDate>\n"
            f"    <description>{desc}</description>\n"
            f"    <category>{lv}</category>\n"
            "  </item>"
        )
    now = _rfc822_from_date(datetime.now().date())
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<rss version="2.0">\n'
        "  <channel>\n"
        "    <title>bioTriage-Open Literature Daily</title>\n"
        f"    <link>{SITE_BASE_URL}/digest/</link>\n"
        "    <description>Highest-evidence life-sciences literature from the bioTriage-Open evidence monitor.</description>\n"
        f"    <lastBuildDate>{now}</lastBuildDate>\n"
        + "".join(items)
        + "  </channel>\n"
        "</rss>\n"
    )


def build_api_v1(papers: list[dict], stats: dict) -> None:
    """预计算 /api/v1/ 静态 JSON（GitHub Pages 上模拟 AIHOT 的公开 API 出口）。"""
    featured = select_daily_featured(papers)
    evidence_top = select_daily_evidence_top(papers)
    weekly = select_weekly(papers)

    api_dir = os.path.join(BUILD_DIR, "api", "v1")
    os.makedirs(api_dir, exist_ok=True)

    def dump(name: str, obj) -> None:
        with open(os.path.join(api_dir, name), "w", encoding="utf-8") as f:
            json.dump(obj, f, ensure_ascii=False, indent=2)

    daily_payload = {
        "criteria": DAILY_FILTER,
        "order": [p["id"] for p in featured],
        "count": len(featured),
        "evidence_top": [p["id"] for p in evidence_top],
        "evidence_top_count": len(evidence_top),
        "top_n": DAILY_TOP_N,
    }

    dump("stats.json", stats)
    dump("featured.json", {"count": len(featured), "papers": featured})
    dump("daily.json", daily_payload)
    dump("weekly.json", weekly)
    dump("news.json", {"stats": stats, "papers": papers, "daily": daily_payload, "weekly": weekly})
    dump("index.json", {
        "name": "bioTriage-Open Evidence Monitor API",
        "version": "v1",
        "updated_at": stats.get("updated_at", ""),
        "base_url": SITE_BASE_URL,
        "endpoints": [
            "/api/v1/news.json",
            "/api/v1/featured.json",
            "/api/v1/daily.json",
            "/api/v1/weekly.json",
            "/api/v1/stats.json",
        ],
    })
    print(f"  Generated /api/v1/ static JSON ({len(os.listdir(api_dir))} files)")


def write_feed_xml(papers: list[dict]) -> None:
    """把 feed.xml 写到 _site 根与 /evidence/ 两个位置。"""
    xml = build_feed_xml(papers)
    for sub in ["", "evidence"]:
        d = BUILD_DIR if sub == "" else os.path.join(BUILD_DIR, "evidence")
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, "feed.xml"), "w", encoding="utf-8") as f:
            f.write(xml)
    print(f"  Generated feed.xml ({len(xml) / 1024:.1f} KB)")


def generate_static_html(papers: list[dict], stats: dict):
    """Pre-render paper cards into static HTML using unified framework fields."""
    level_order = {"L4": 9, "L3.5": 8, "L3": 7, "L2b": 6, "L2a": 5, "L1b": 4, "L1a": 3, "L1": 2, "L0": 1}

    cards_html = ""
    for paper in papers:
        lv = paper.get("evidenceLevel", "L1a")
        is_kb = (paper.get("type") or paper.get("source")) == "knowledge_base"
        kb_class = ' kb-entry' if is_kb else ''

        # Badges
        badges = ""
        rp = paper.get("researchPriority", "")
        if rp and rp != "N/A":
            badges += f'<span class="priority-badge priority-{rp.lower()}">{rp}</span>'
        if is_kb:
            badges += '<span class="kb-badge">Curated</span>'

        # Evidence levels line
        ev_parts = []
        if paper.get("porcineEvidenceLevel"):
            ev_parts.append(f'Porcine: {paper["porcineEvidenceLevel"]}')
        if paper.get("murineEvidenceLevel"):
            ev_parts.append(f'Murine: {paper["murineEvidenceLevel"]}')
        ev_line = " | ".join(ev_parts) if ev_parts else paper.get("modelSystem", "")

        # Nodes
        nodes_html = "".join(f'<span class="node-tag">{n}</span>' for n in paper.get("nodes", []))

        # Compartment tags (new)
        comps = paper.get("compartmentsCovered", [])
        comp_html = ""
        if comps:
            comp_icons = {"luminal": "Lumen", "epithelial": "Epi", "microenvironment": "MicroEnv"}
            comp_tags = "".join(
                f'<span class="compartment-tag comp-{c}">{comp_icons.get(c, c)}</span>'
                for c in comps
            )
            comp_html = f'<div class="paper-compartments">{comp_tags}</div>'

        # Matrix bars — unified dimensions with correct scales
        fwd = paper.get("forwardPathway", paper.get("effectiveness", 0))
        rev = paper.get("reversePathway", paper.get("safety", 0))
        coup = paper.get("couplingDepth", paper.get("coupling", 0))
        depth = paper.get("measurementDepth", 0)

        dims = [
            ("forwardPathway", "Forward (Microbe→Host)", fwd, 4, "/4"),
            ("reversePathway", "Reverse (Host→Microbiome)", rev, 4, "/4"),
            ("couplingDepth", "Bidirectional Coupling", coup, 4, "/4"),
            ("measurementDepth", "Measurement Depth", depth, 2, "/2"),
        ]
        matrix_html = ""
        for dim_id, label, val, scale, suffix in dims:
            pct = min(val / max(scale, 1) * 100, 100)
            matrix_html += f'''<div class="matrix-item" data-dim="{dim_id}">
                <span class="matrix-label">{label}</span>
                <span class="matrix-bar"><span class="matrix-fill" style="width:{pct}%"></span></span>
                <span class="matrix-val">{val}{suffix}</span>
            </div>'''

        # Title: clicking opens evaluation detail modal
        paper_id = paper.get("id", "")
        title_text = paper.get("title", "")
        title_html = f'<a href="#" class="paper-title-link" data-paper-id="{paper_id}" onclick="return false">{title_text}</a>'

        # Multi-backup links (only render if there are valid URLs)
        all_links = paper.get("links", [])
        if not all_links:
            url = paper.get("url", "")
            if url:
                all_links = [{"type": "primary", "label": "Source", "url": url}]
        valid_links = [l for l in all_links if l.get("url", "").strip()]
        links_html = ''
        if valid_links:
            links_html = '<div class="paper-links">'
            for link in valid_links:
                link_url = link.get("url", "")
                link_label = link.get("label", "Link")
                link_type = link.get("type", "")
                links_html += f'<a href="{link_url}" target="_blank" rel="noopener noreferrer" class="paper-link paper-link-{link_type}">{link_label}</a> '
            links_html += f'<button class="report-broken-btn" data-paper-id="{paper_id}" title="Report broken link">Report</button>'
            links_html += '</div>'

        cards_html += f'''<article class="paper-card{kb_class}" data-paper-id="{paper_id}">
            <div class="paper-header">
                <div class="paper-source">
                    <span class="paper-journal">{paper.get("journal", "")}</span>
                    <span class="paper-badges">{badges}</span>
                </div>
                <div class="paper-right">
                    <span class="paper-date">{paper.get("pubDate", "")}</span>
                    <span class="level-badge level-{lv.lower()}">{lv}</span>
                </div>
            </div>
            <h2 class="paper-title">{title_html}</h2>
            <p class="paper-evidence-levels">{ev_line}</p>
            <p class="paper-abstract">{paper.get("abstract", "")[:600]}</p>
            {links_html}
            <div class="paper-nodes">{nodes_html}</div>
            {comp_html}
            <div class="paper-matrix">{matrix_html}</div>
            <div class="paper-summary">{paper.get("summary", "")}</div>
            <div class="paper-limitation">{'Limitation: ' + paper["keyLimitation"] if paper.get("keyLimitation") else ''}</div>
            <div class="paper-framework">{'Framework: ' + paper["frameworkAlignment"] if paper.get("frameworkAlignment") and paper["frameworkAlignment"] != "Pending AI assessment" else ''}</div>
        </article>'''

    # Read template and inject cards
    src_index = os.path.join(SRC_DIR, "index.html")
    with open(src_index, "r", encoding="utf-8") as f:
        template = f.read()

    # Embed paper data as inline JSON so modal works before JS loads news.json
    papers_json = json.dumps(papers, ensure_ascii=False)
    papers_script = f'<script>window.__PAPERS__ = {papers_json};</script>'

    feed_html = f'''<div id="feed">
        {cards_html}
    </div>
    {papers_script}'''

    result = template.replace("<!-- FEED_PLACEHOLDER -->", feed_html)
    return result


def create_robots():
    """robots.txt：放行检索型 / 回答型 AI 爬虫（含 JSON 数据），只挡训练型与批量采集型 UA（自愿协议）。"""
    base = "https://haonl-7.github.io/bioTriage/"
    lines = [
        "# bioTriage-Open",
        "# Retrieval and answer-time AI agents are welcome, including the JSON data.",
        "# Training-only crawlers stay disallowed.",
        "",
        "User-agent: *",
        "Allow: /",
        "Disallow: /evidence/data/",
        "Disallow: /*/data/",
        "",
        "# Answer-time / search crawlers: full access (incl. /search/data and /api/v1)",
        "User-agent: OAI-SearchBot",
        "User-agent: ChatGPT-User",
        "User-agent: Claude-User",
        "User-agent: Claude-SearchBot",
        "User-agent: PerplexityBot",
        "User-agent: Perplexity-User",
        "User-agent: Googlebot",
        "User-agent: bingbot",
        "User-agent: DuckDuckBot",
        "User-agent: Applebot",
        "Allow: /",
        "",
        "# Training-type / bulk crawlers (voluntary opt-out)",
        "User-agent: GPTBot",
        "Disallow: /",
        "",
        "User-agent: CCBot",
        "Disallow: /",
        "",
        "User-agent: Google-Extended",
        "Disallow: /",
        "",
        "User-agent: Bytespider",
        "Disallow: /",
        "",
        "User-agent: Amazonbot",
        "Disallow: /",
        "",
        "User-agent: ClaudeBot",
        "Disallow: /",
        "",
        "Sitemap: " + base + "sitemap.xml",
        "",
    ]
    out = os.path.join(BUILD_DIR, "robots.txt")
    with open(out, "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(lines))
    print("  Created robots.txt")


def create_llms():
    """llms.txt：给大模型与 AI 代理的站点说明书（https://llmstxt.org 约定）。"""
    base = "https://haonl-7.github.io/bioTriage/"
    data_repo = "https://github.com/haonL-7/bioTriage-data"
    channels = [
        ("computational-genomics", "Computational Genomics & Epigenomics"),
        ("metagenomics-informatics", "Metagenomics & Microbiome Informatics"),
        ("structural-bioinformatics", "Structural Bioinformatics & Protein Science"),
        ("systems-biology", "Systems Biology & Network Analysis"),
        ("single-cell-omics", "Single-Cell & Spatial Omics"),
        ("ml-biology", "Machine Learning for Biological Data"),
        ("databases-knowledge-graphs", "Biological Databases & Knowledge Graphs"),
        ("ai-drug-discovery", "AI-Driven Drug Discovery"),
        ("molecular-cellular-biology", "Molecular & Cellular Biology"),
        ("immunology-host-microbe", "Immunology & Host-Microbe Interactions"),
        ("neuroscience-circuits", "Neuroscience & Neural Circuits"),
        ("cancer-biology", "Cancer Biology & Tumor Microenvironment"),
        ("developmental-stem-cells", "Developmental & Stem Cell Biology"),
        ("microbiology-infectious-disease", "Microbiology & Infectious Disease"),
        ("physiology-metabolism", "Physiology & Systemic Metabolism"),
        ("pharmacology-chemical-biology", "Pharmacology & Chemical Biology"),
    ]
    lines = [
        "# bioTriage-Open",
        "",
        "> Evidence-graded life-sciences literature: 30,501 papers searchable in the browser —",
        "> the Aella biomedical subset plus this site's curated channels and gut evidence monitor —",
        "> with AI summaries, an importance rating (High/Medium/Low) and, where the abstract states",
        "> the design, a deterministic design-strength tier (L1a, L1b, L2, L3, L3.5, L4).",
        "",
        "bioTriage-Open is an independent, free, ad-free, tracker-free literature monitor.",
        "Chinese name: 拜文 (Baiwen).",
        "Grading rules are public in the MS1-MS3 methodology pages. Each paper is graded with an",
        "explicit rubric; only the importance rating is a model judgement, the design tier is a",
        "keyword rule. Verify before citing; research assistance only, not medical advice.",
        "",
        "## Search",
        "",
        "- [Search & Ask](" + base + "search/): full-text search over 30,501 papers (title + abstract snippet); filter by domain or source, or press Ask AI for a cited answer.",
        "- [Search URL template](" + base + "search/?q=gut+microbiome): " + base + "search/?q=<query> — append &ask=1 to also ask the assistant.",
        "- [Search index manifest](" + base + "search/data/manifest.json): JSON — total, shard list, counts per domain and source; shards are part-000.json … part-015.json in the same directory.",
        "- [Search index shard example](" + base + "search/data/part-000.json): a JSON array of {`i`, `t`, `y`, `d`, `g`, `a`, `s`} = id, title, year, domain, journal, abstract snippet (180 chars), source.",
        "",
        "## Data",
        "",
        "- [" + "bioTriage-data" + "](" + data_repo + "): daily snapshots — `channels/<slug>/papers.json` (latest 60 per channel: title, abstract, summary, significance, confidence, tags), `aella/part-000.json` … (29,998 papers), `evidence/news.json`, `snapshots/` (last 90 days).",
        "- [Aella manifest](https://raw.githubusercontent.com/haonL-7/bioTriage-data/main/aella/manifest.json): counts, sha256 per shard, domain list.",
        "- [Static API v1](" + base + "api/v1/index.json): precomputed JSON — news.json, featured.json, daily.json, weekly.json, stats.json.",
        "- [Sitemap](" + base + "sitemap.xml) · [RSS feed](" + base + "feed.xml)",
        "",
        "",
        "## API",
        "",
        "- [Search API](https://1477715351-0lu4gk6z6i.ap-chengdu.tencentscf.com/api/search?q=gut+microbiome&limit=20): read-only JSON search over the same 30,501-paper index. Query params: `q` (required), `domain`, `source` (aella | biortriage | evidence), `limit` (1-50, default 20). Returns `{query, total, returned, results: [{id, title, year, domain, journal, snippet, source, url}]}`. No account, no LLM call, rate-limited per IP; read-only.",
        "- [Search API for a single question](https://1477715351-0lu4gk6z6i.ap-chengdu.tencentscf.com/api/search?q=single-cell+trajectory&limit=10): same endpoint, example query.",
        "",
        "## Channels",
        "",
    ]
    for slug, name in channels:
        lines.append("- [" + name + "](" + base + slug + "/)")
    lines.append("- [Gut Microbiome Co-Metabolism](" + base + "scfa/daily/)")
    lines += [
        "",
        "## Methodology",
        "",
        "- [MS1 — Four-dimensional evidence matrix](" + base + "ms1/): D I forward, D II reverse, D III coupling, D IV measurement depth; association claims need a stated reference expectation.",
        "- [MS2 — Six-tier evidence framework](" + base + "ms2/): L1a, L1b, L2, L2s, L3, L3.5, L4; the same tiers read species-agnostically as the per-paper design-strength tier.",
        "- [MS3 — Bayesian evidence synthesis](" + base + "ms3/): compound-edge conjunction, expected information gain, experiment prioritization.",
        "",
        "## About",
        "",
        "- [About the project](" + base + "about/) · [Account sign-in](" + base + "account/) (ORCID or GitHub)",
        "",
        "## Notes",
        "",
        "- AI summaries, importance ratings and design tiers are machine-generated; verify before citing.",
        "- Research assistance only, not medical advice.",
        "",
    ]
    out = os.path.join(BUILD_DIR, "llms.txt")
    with open(out, "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(lines))
    print("  Created llms.txt")

def create_security_txt():
    """生成 /.well-known/security.txt（漏洞披露联系方式）。"""
    d = os.path.join(BUILD_DIR, ".well-known")
    os.makedirs(d, exist_ok=True)
    lines = [
        "Contact: mailto:haon.liu@outlook.com",
        "Expires: 2027-12-31T00:00:00Z",
        "Preferred-Languages: zh, en",
        "Canonical: https://haonl-7.github.io/bioTriage/.well-known/security.txt",
        "",
    ]
    with open(os.path.join(d, "security.txt"), "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(lines))
    print("  Created .well-known/security.txt")


def create_sitemap():
    """生成 sitemap.xml（供 Google Search Console / 百度提交收录）"""
    base = "https://haonl-7.github.io/bioTriage/"
    pages = ["", "digest/", "search/", "ms1/", "ms2/", "ms3/", "about/", "support/", "stars/",
             "account/", "starred/", "channels/", "privacy/", "contact/", "app/", "scfa/daily/", "scfa/weekly/",
             "computational-genomics/", "metagenomics-informatics/", "structural-bioinformatics/",
             "systems-biology/", "single-cell-omics/", "ml-biology/",
             "databases-knowledge-graphs/", "ai-drug-discovery/",
             "molecular-cellular-biology/", "immunology-host-microbe/", "neuroscience-circuits/", "cancer-biology/", "developmental-stem-cells/", "microbiology-infectious-disease/", "physiology-metabolism/", "pharmacology-chemical-biology/"]
    today = datetime.now().date().isoformat()
    items = "".join(
        "  <url><loc>%s%s</loc><lastmod>%s</lastmod></url>\n" % (base, page, today)
        for page in pages)
    xml = ('<?xml version="1.0" encoding="UTF-8"?>\n'
           '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
           + items + '</urlset>\n')
    with open(os.path.join(BUILD_DIR, "sitemap.xml"), "w", encoding="utf-8") as f:
        f.write(xml)
    print("  Created sitemap.xml (%d urls)" % len(pages))

    # IndexNow 校验文件（Bing / Yandex / Naver 主动推送用）
    indexnow_key = "biotriageopen2026indexnowkey"
    with open(os.path.join(BUILD_DIR, indexnow_key + ".txt"), "w", encoding="utf-8") as f:
        f.write(indexnow_key)
    print("  Created IndexNow key file")


def create_nojekyll():
    """创建 .nojekyll 文件（告诉 GitHub Pages 不要用 Jekyll 处理）"""
    nojekyll_path = os.path.join(BUILD_DIR, ".nojekyll")
    with open(nojekyll_path, "w") as f:
        f.write("")
    print("  Created .nojekyll")


def resolve_repo_dir(name: str) -> str | None:
    """仓库根下的子目录：PROJECT_ROOT 指向 ai-news/，仓库根是它的上一级（兼容两种布局）。"""
    for base in (os.path.join(PROJECT_ROOT, ".."), PROJECT_ROOT):
        candidate = os.path.join(base, name)
        if os.path.isdir(candidate):
            return candidate
    return None


def deploy_account_page(build_root: str = BUILD_DIR) -> bool:
    """复制仓库根 account/ -> <build>/account/（GitHub Pages 账户页）。目录不存在只警告不失败。"""
    account_src = resolve_repo_dir("account")
    if account_src is None:
        print("  WARNING: account/ not found (GitHub Pages 账户页未发布)")
        return False
    account_dst = os.path.join(build_root, "account")
    if os.path.exists(account_dst):
        shutil.rmtree(account_dst)
    shutil.copytree(account_src, account_dst)
    print(f"  Deployed /account/ GitHub Pages account page ({len(os.listdir(account_dst))} files)")
    return True


def print_summary(news_list: list[dict], stats: dict):
    """Print build summary"""
    print("\n" + "=" * 60)
    print("  Build Summary")
    print("=" * 60)
    print(f"   Papers: {stats['total_papers']}")
    print(f"   Avg Forward (Microbe->Host): {stats['avg_forward']}")
    print(f"   Avg Reverse (Host->Microbiome): {stats['avg_reverse']}")
    print(f"   Avg Coupling: {stats['avg_coupling']}")
    print(f"   Avg Meas. Depth: {stats['avg_measurement_depth']}")
    print(f"   Evidence levels: {stats['evidence_levels']}")
    print(f"   Updated: {stats['updated_at_human']}")
    print(f"\n   Top nodes: {dict(sorted(stats['node_distribution'].items(), key=lambda x: -x[1])[:8])}")
    print("=" * 60)


# ==================== 主入口 ====================

def main():
    print("=" * 60)
    print("  Co-Metabolism Evidence Monitor - Build")
    print(f"  Time: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    print("=" * 60)

    # Step 1: Always load the curated knowledge base
    print("\n[1/4] Loading curated knowledge base...")
    kb_entries = load_json(KNOWLEDGE_BASE_FILE)
    if not isinstance(kb_entries, list):
        kb_entries = []
    print(f"  Knowledge base: {len(kb_entries)} curated entries")

    # Step 2: Load daily crawled + AI-evaluated papers
    print("\n[2/4] Loading daily crawled papers...")
    scored = load_json(SCORED_ARTICLES_FILE)
    if not isinstance(scored, list):
        print("  No scored articles, checking raw...")
        scored = load_json(RAW_ARTICLES_FILE)
        if not isinstance(scored, list):
            scored = []

    # Convert crawled papers to frontend format
    new_papers = build_news_data(scored)

    # AIHOT 移植：事件归并 —— 同一论文的多来源版本（PubMed/bioRxiv/Europe PMC/S2/arXiv）合成一条事件
    n_before_merge = len(new_papers)
    new_papers = merge_multi_source_events(new_papers)
    print(f"  Event merge: {n_before_merge} papers -> {len(new_papers)} events")

    # Deduplicate against knowledge base
    fresh_papers = []
    dup_count = 0
    for paper in new_papers:
        if is_duplicate(paper.get("title", ""), kb_entries):
            dup_count += 1
        else:
            fresh_papers.append(paper)
    print(f"  Crawled: {len(new_papers)} -> {len(fresh_papers)} new (removed {dup_count} duplicates)")

    # Step 3: Merge KB + new papers, apply parent node grouping
    print("\n[3/4] Building static site...")
    # Add parent group nodes to KB entries
    for entry in kb_entries:
        entry["nodes"] = add_parent_nodes(entry.get("nodes", []))
    # Add parent group nodes to crawled papers
    for paper in fresh_papers:
        paper["nodes"] = add_parent_nodes(paper.get("nodes", []))
    all_papers = kb_entries + fresh_papers
    print(f"  Total entries: {len(all_papers)} ({len(kb_entries)} curated + {len(fresh_papers)} new)")

    # 统一补热度（每日精选小漏斗的信号源），放在统计/静态页生成之前，保证 heat 全站一致
    # 先 OpenAlex（免费无 key、含预印本），再用 Semantic Scholar 兜底 arXiv 等
    _enrich_heat_openalex(all_papers)
    _enrich_heat(all_papers)

    # 计算时效与平均引用（日报排序口径：优先最新发表，再按平均引用降序）
    for _p in all_papers:
        _p["ageDays"] = _age_days(_p)
        _p["citationRate"] = round(_citation_rate(_p), 1)

    # Load eval stats
    eval_stats = {}
    stats_file = os.path.join(DATA_DIR, "eval_stats.txt")
    if os.path.exists(stats_file):
        with open(stats_file, "r", encoding="utf-8") as f:
            for pair in f.read().strip().split(","):
                if "=" in pair:
                    k, v = pair.split("=", 1)
                    try:
                        eval_stats[k] = int(v)
                    except ValueError:
                        eval_stats[k] = v
    if not eval_stats:
        eval_stats = {"deepseek": 0, "glm": 0, "local": 0, "total": 0}

    stats = build_stats(all_papers, eval_stats)
    evidence_dir = create_build_dir()

    # Copy CSS and JS to /evidence/
    for filename in os.listdir(SRC_DIR):
        src_file = os.path.join(SRC_DIR, filename)
        dst_file = os.path.join(evidence_dir, filename)
        if os.path.isfile(src_file) and not filename.endswith('.html'):
            shutil.copy2(src_file, dst_file)

    # Generate pre-rendered HTML for evidence monitor → /evidence/index.html
    static_html = generate_static_html(all_papers, stats)
    evidence_index_path = os.path.join(evidence_dir, "index.html")
    with open(evidence_index_path, "w", encoding="utf-8") as f:
        f.write(static_html)
    # /evidence/ 页面已下线：保留一个跳转到 /scfa/daily/ 的存根，避免旧书签 404
    with open(evidence_index_path, "w", encoding="utf-8") as f:
        f.write('<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">'
                '<title>Moved — SCFA Daily</title>'
                '<meta http-equiv="refresh" content="0; url=../scfa/daily/">'
                '<link rel="canonical" href="../scfa/daily/">'
                '</head><body><p>This page has moved to '
                '<a href="../scfa/daily/">SCFA Daily</a>.</p></body></html>')
    print("  /evidence/index.html -> redirect stub to /scfa/daily/")

    write_news_json(all_papers, stats, evidence_dir)
    # AIHOT 移植：预计算公开层 feed.xml + /api/v1/ 静态 JSON
    write_feed_xml(all_papers)
    build_api_v1(all_papers, stats)
    create_nojekyll()
    create_sitemap()
    create_robots()
    create_llms()
    create_security_txt()

    # Deploy BioTriage main page → /index.html
    biotriage_src = os.path.join(PROJECT_ROOT, "..", "biotriage.html")
    if not os.path.exists(biotriage_src):
        biotriage_src = os.path.join(PROJECT_ROOT, "biotriage.html")
    if os.path.exists(biotriage_src):
        shutil.copy2(biotriage_src, os.path.join(BUILD_DIR, "index.html"))
        print(f"  Deployed BioTriage homepage -> /index.html")
    else:
        print(f"  WARNING: biotriage.html not found at {biotriage_src}")

    # Deploy manuscript sub-pages
    for ms_dir in ["ms1", "ms2", "ms3", "about", "app", "search"]:
        ms_src = os.path.join(PROJECT_ROOT, "..", ms_dir)
        if not os.path.exists(ms_src):
            ms_src = os.path.join(PROJECT_ROOT, ms_dir)
        if os.path.exists(ms_src):
            ms_dst = os.path.join(BUILD_DIR, ms_dir)
            if os.path.exists(ms_dst):
                shutil.rmtree(ms_dst)
            shutil.copytree(ms_src, ms_dst)
            print(f"  Deployed /{ms_dir}/ manuscript page")

    # Deploy literature daily page
    daily_src = os.path.join(PROJECT_ROOT, "..", "scfa", "daily")
    if not os.path.exists(daily_src):
        daily_src = os.path.join(PROJECT_ROOT, "scfa", "daily")
    if os.path.exists(daily_src):
        os.makedirs(os.path.join(BUILD_DIR, "scfa"), exist_ok=True)
        daily_dst = os.path.join(BUILD_DIR, "scfa", "daily")
        if os.path.exists(daily_dst):
            shutil.rmtree(daily_dst)
        shutil.copytree(daily_src, daily_dst)
        print("  Deployed /scfa/daily/ SCFA channel daily page")

    # Deploy literature weekly page (AIHOT 移植：周报，复用 daily 样式)
    weekly_src = os.path.join(PROJECT_ROOT, "..", "scfa", "weekly")
    if not os.path.exists(weekly_src):
        weekly_src = os.path.join(PROJECT_ROOT, "scfa", "weekly")
    if os.path.exists(weekly_src):
        weekly_dst = os.path.join(BUILD_DIR, "scfa", "weekly")
        if os.path.exists(weekly_dst):
            shutil.rmtree(weekly_dst)
        shutil.copytree(weekly_src, weekly_dst)
        print("  Deployed /scfa/weekly/ SCFA channel weekly page")

    # Deploy shared assets (support QR 等)
    assets_src = os.path.join(PROJECT_ROOT, "..", "assets")
    if not os.path.exists(assets_src):
        assets_src = os.path.join(PROJECT_ROOT, "assets")
    if os.path.exists(assets_src):
        assets_dst = os.path.join(BUILD_DIR, "assets")
        if os.path.exists(assets_dst):
            shutil.rmtree(assets_dst)
        shutil.copytree(assets_src, assets_dst)
        print("  Deployed /assets/ shared assets")

    # Deploy stars page
    stars_src = os.path.join(PROJECT_ROOT, "..", "stars")
    if not os.path.exists(stars_src):
        stars_src = os.path.join(PROJECT_ROOT, "stars")
    if os.path.exists(stars_src):
        stars_dst = os.path.join(BUILD_DIR, "stars")
        if os.path.exists(stars_dst):
            shutil.rmtree(stars_dst)
        shutil.copytree(stars_src, stars_dst)
        print("  Deployed /stars/ page")

    # Deploy /channels/ page
    channels_src = os.path.join(PROJECT_ROOT, "..", "channels")
    if not os.path.exists(channels_src):
        channels_src = os.path.join(PROJECT_ROOT, "channels")
    if os.path.exists(channels_src):
        channels_dst = os.path.join(BUILD_DIR, "channels")
        if os.path.exists(channels_dst):
            shutil.rmtree(channels_dst)
        shutil.copytree(channels_src, channels_dst)
        print("  Deployed /channels/ page")

    # Deploy /privacy/ page
    privacy_src = os.path.join(PROJECT_ROOT, "..", "privacy")
    if not os.path.exists(privacy_src):
        privacy_src = os.path.join(PROJECT_ROOT, "privacy")
    if os.path.exists(privacy_src):
        privacy_dst = os.path.join(BUILD_DIR, "privacy")
        if os.path.exists(privacy_dst):
            shutil.rmtree(privacy_dst)
        shutil.copytree(privacy_src, privacy_dst)
        print("  Deployed /privacy/ page")

    # Deploy contact page
    contact_src = os.path.join(PROJECT_ROOT, "..", "contact")
    if not os.path.exists(contact_src):
        contact_src = os.path.join(PROJECT_ROOT, "contact")
    if os.path.exists(contact_src):
        contact_dst = os.path.join(BUILD_DIR, "contact")
        if os.path.exists(contact_dst):
            shutil.rmtree(contact_dst)
        shutil.copytree(contact_src, contact_dst)
        print("  Deployed /contact/ page")

    # Deploy support page
    support_src = os.path.join(PROJECT_ROOT, "..", "support")
    if not os.path.exists(support_src):
        support_src = os.path.join(PROJECT_ROOT, "support")
    if os.path.exists(support_src):
        support_dst = os.path.join(BUILD_DIR, "support")
        if os.path.exists(support_dst):
            shutil.rmtree(support_dst)
        shutil.copytree(support_src, support_dst)
        print("  Deployed /support/ support page")

    # Deploy starred collection page
    starred_src = os.path.join(PROJECT_ROOT, "..", "starred")
    if not os.path.exists(starred_src):
        starred_src = os.path.join(PROJECT_ROOT, "starred")
    if os.path.exists(starred_src):
        starred_dst = os.path.join(BUILD_DIR, "starred")
        if os.path.exists(starred_dst):
            shutil.rmtree(starred_dst)
        shutil.copytree(starred_src, starred_dst)
        print("  Deployed /starred/ starred collection page")

    # Deploy GitHub Pages account page (Bearer token 模式，见 docs/ORCID账号系统.md §13)
    deploy_account_page()

    # Deploy lightweight curation channels (already built by lightweight/build_channel.py)
    lightweight_dir = os.path.join(PROJECT_ROOT, "..", "lightweight")
    if not os.path.exists(lightweight_dir):
        lightweight_dir = os.path.join(PROJECT_ROOT, "lightweight")
    for ch_key in ["computational-genomics"]:
        ch_src = os.path.join(BUILD_DIR, ch_key)
        if os.path.exists(ch_src):
            print(f"  Lightweight channel /{ch_key}/ ready ({' '.join(os.listdir(ch_src))})")
        else:
            print(f"  NOTE: /{ch_key}/ not built yet. Run: python lightweight/build_channel.py {ch_key}")

    # Step 4: Summary
    print("\n[4/4] Build complete!")
    print_summary(all_papers, stats)
    return 0


if __name__ == "__main__":
    sys.exit(main())
