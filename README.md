# ridges-agent

Ridges（Bittensor SN62）テスト生成部門向けのエージェントと、公開サンプルでの実力測定一式。

- `agent.py` … 本番に提出するエージェント本体
- `local/` … 公開サンプル（ridges-bench）で採点する手元テスト
- `.github/workflows/ab.yml` … GitHub Actions で実力測定を回すワークフロー

## 実力測定の回し方

1. Settings → Secrets and variables → Actions に `OPENROUTER_API_KEY` を登録（上限付きのキー）
2. Actions → ab-compare → Run workflow（初期値：本体のみ・6問・上限$2）
3. 終わったら Summary の結果を確認

結果ファイルには問題文や採点の詳細が入るので、このリポジトリは非公開のままにする。
