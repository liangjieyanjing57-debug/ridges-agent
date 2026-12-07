#!/usr/bin/env python3
"""Collect every <fixture>.result.json under a directory into one summary.

  report.py <results dir>  ->  <results dir>/summary.md and all.json

The summary is in Japanese, for the owner; it is also appended to
$GITHUB_STEP_SUMMARY when that is set.
"""
import json
import os
import sys
from pathlib import Path

SHORT = {"v3-yamlcpp-e6225d04": "リポジトリ修正(yaml-cpp)", "v3-terminal-urlooker-651460ec": "端末スクリプト(urlooker)"}
STATUS = {"budget_stop": "上限で停止", "timeout": "時間切れ", "error": "エラー", "missing": "結果なし"}


def outcome(result):
    if result.get("status") == "answered":
        grade = result.get("grade_status") or "未採点"
        if grade.startswith("abandoned"):
            return f"採点不能（{grade}）"
        mark = "合格" if result.get("passed") else ("不合格" if result.get("grade_status") else "未採点")
        return f"{mark}（{result.get('checks_passed', 0)}/{result.get('checks_total', 0)}）" if result.get("checks_total") else f"{mark}（{grade}）"
    return STATUS.get(result.get("status"), str(result.get("status")))


def main():
    root = Path(sys.argv[1] if len(sys.argv) > 1 else "results")
    results = [json.loads(p.read_text()) for p in sorted(root.rglob("*.result.json"))]
    lines = ["## Hone オフライン試験の結果", ""]
    if not results:
        lines.append("結果がありません（試験が走らなかったか、全件が途中で失敗しました）。")
    else:
        lines += ["| モデル | 課題 | 結果 | 解答時間 | 呼び出し回数 | ファイル操作 | 入力 / 出力トークン | 費用 | 提供元 |",
                  "|---|---|---|---|---|---|---|---|---|"]
        for r in results:
            cost = f"${r.get('cost_usd', 0):.4f}" + ("" if r.get("cost_source") == "reported" else "（推定）")
            if r.get("unknown_cost_upper_usd"):
                cost += f" ＋不明最大${r['unknown_cost_upper_usd']:.3f}"
            lines.append(
                f"| {r.get('model')} ({r.get('reasoning_effort')}) | {SHORT.get(r.get('fixture'), r.get('fixture'))} "
                f"| {outcome(r)} | {r.get('solve_seconds', '?')}秒 | {r.get('model_calls', '?')} "
                f"| {r.get('workspace_tool_calls', '-')} | {r.get('prompt_tokens', 0):,} / {r.get('completion_tokens', 0):,} "
                f"| {cost} | {', '.join(r.get('providers') or []) or '-'} |")
        lines.append("")
        by_model = {}
        for r in results:
            by_model.setdefault(f"{r.get('model')} ({r.get('reasoning_effort')})", []).append(r)
        lines.append("| モデル | 合計費用 | 1課題あたり | 合格 |")
        lines.append("|---|---|---|---|")
        for model, rs in by_model.items():
            total = sum(r.get("cost_usd", 0) for r in rs)
            passed = sum(1 for r in rs if r.get("passed"))
            lines.append(f"| {model} | ${total:.4f} | ${total / len(rs):.4f} | {passed}/{len(rs)} |")
        lines.append("")
        grand = sum(r.get("cost_usd", 0) for r in results)
        lines.append(f"この回の支出の合計：${grand:.4f}（OpenRouter の報告値。推定と書いた行は単価からの計算）")
        problems = [r for r in results if r.get("error") or r.get("grade_error")]
        if problems:
            lines += ["", "止まった理由："]
            for r in problems:
                lines.append(f"- {r.get('model')} / {SHORT.get(r.get('fixture'), r.get('fixture'))}："
                             f"{' '.join((r.get('error') or r.get('grade_error')).split())[:240]}")
    text = "\n".join(lines) + "\n"
    (root / "summary.md").write_text(text)
    (root / "all.json").write_text(json.dumps(results, ensure_ascii=False, indent=1))
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as handle:
            handle.write(text)
    print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
