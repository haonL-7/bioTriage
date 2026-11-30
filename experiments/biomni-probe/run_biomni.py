#!/usr/bin/env python3
"""把 papers.json 交给 Biomni 跑一遍，输出 biomni_out.json。

前置：已在 conda 环境 biomni_e1 中安装 Biomni，并配置好模型密钥。
本脚本未在作者环境实测（沙箱禁网、无 conda 环境），首次运行请先 --dry-run。

用法：
    python run_biomni.py --dry-run          # 只打印将要发送的提示，不调用模型
    python run_biomni.py --limit 3          # 先跑 3 篇，控成本
    python run_biomni.py                    # 全部跑完
"""
import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
RUBRIC = """你是生命科学文献评估代理。仅依据给出的标题与摘要判断，不要联网检索。

对每一篇给出：
- significance：只能是 High / Medium / Low
  High = 提出新方法/机制/资源，或改变既有结论，且证据链完整（对照、样本量、统计、可复现）
  Medium = 有明确增量（新数据、新应用、性能提升），但结论范围有限或验证不充分
  Low = 增量微小、方法常规、或结论缺乏支撑
- evidence：不超过 60 字，指出据以定级的具体证据（样本量、对照、统计检验、数据来源）
- summary：不超过 80 字的中文摘要

只输出 JSON 数组，字段 id / significance / evidence / summary，不要多余文字。"""


def load_papers():
    with open(os.path.join(HERE, "papers.json"), encoding="utf-8") as f:
        return json.load(f)


def build_prompt(papers):
    lines = [RUBRIC, "", "论文列表："]
    for p in papers:
        lines += [
            "",
            "id: %s" % p["id"],
            "标题: %s" % (p.get("title") or ""),
            "期刊: %s" % (p.get("journal") or ""),
            "摘要: %s" % (p.get("abstract") or ""),
        ]
    return "\n".join(lines)


def strip_json(text):
    """从模型返回里抠出 JSON 数组。"""
    start = text.find("[")
    end = text.rfind("]")
    if start == -1 or end == -1:
        raise ValueError("响应里没有 JSON 数组")
    return json.loads(text[start:end + 1])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=0, help="只跑前 N 篇（0 = 全部）")
    ap.add_argument("--dry-run", action="store_true", help="只打印提示，不调用模型")
    args = ap.parse_args()

    papers = load_papers()
    if args.limit:
        papers = papers[:args.limit]
    prompt = build_prompt(papers)

    if args.dry_run:
        print(prompt)
        print("\n--- dry run：%d 篇，未调用模型 ---" % len(papers))
        return

    try:
        from biomni.agent import A1  # noqa: F401
    except Exception as exc:  # 环境未就绪时给出明确指引
        print("无法导入 Biomni（%s）。请先：conda activate biomni_e1 && pip install -e ." % exc)
        sys.exit(2)

    agent = A1(path="./data", llm="claude-3-5-sonnet-latest")
    answer = agent.go(prompt)
    text = answer if isinstance(answer, str) else json.dumps(answer, ensure_ascii=False)
    rows = strip_json(text)

    out = os.path.join(HERE, "biomni_out.json")
    with open(out, "w", encoding="utf-8") as f:
        json.dump(rows, f, ensure_ascii=False, indent=2)
    print("已写入 %s（%d 条）。下一步：python compare.py" % (out, len(rows)))


if __name__ == "__main__":
    main()
