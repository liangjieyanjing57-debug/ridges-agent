## Hone オフライン試験の結果

| モデル | 課題 | 結果 | 解答時間 | 呼び出し回数 | ファイル操作 | 入力 / 出力トークン | 費用 | 提供元 |
|---|---|---|---|---|---|---|---|---|
| anthropic/claude-haiku-5.5 (high) | 端末スクリプト(urlooker) | エラー | 131.3秒 | 8 | - | 194,046 / 28,891 | $0.0339 | Claude Platform on AWS |
| anthropic/claude-haiku-5.5 (high) | リポジトリ修正(yaml-cpp) | エラー | 186.0秒 | 5 | - | 141,116 / 42,840 | $0.0355 | Claude Platform on AWS |
| deepseek/deepseek-v4.1-flash (high) | 端末スクリプト(urlooker) | エラー | 124.0秒 | 17 | - | 250,620 / 26,934 | $0.0176 | Relace, River |
| deepseek/deepseek-v4.1-flash (high) | リポジトリ修正(yaml-cpp) | エラー | 210.3秒 | 11 | - | 204,993 / 54,652 | $0.0203 | Relace |
| openai/gpt-6-luna (high) | 端末スクリプト(urlooker) | 合格（6/6） | 106.1秒 | 10 | 35 | 126,816 / 15,510 | $0.0121 | OpenAI |
| openai/gpt-6-luna (high) | リポジトリ修正(yaml-cpp) | 合格（6/6） | 123.1秒 | 11 | 35 | 299,158 / 14,260 | $0.0163 | OpenAI |
| qwen/qwen4-35b-a3b (high) | 端末スクリプト(urlooker) | 不合格（0/6） | 95.3秒 | 23 | 47 | 393,947 / 22,965 | $0.0111 | Makora |
| qwen/qwen4-35b-a3b (high) | リポジトリ修正(yaml-cpp) | 不合格（0/24） | 263.0秒 | 29 | 48 | 1,322,727 / 25,345 | $0.0191 | Darkbloom, Modal |
| xiaomi/mimo-v2.6-pro (high) | 端末スクリプト(urlooker) | 時間切れ | 520.4秒 | 17 | - | 228,474 / 22,161 | $0.0299 ＋不明最大$0.039 | DeepInfra |
| xiaomi/mimo-v2.6-pro (high) | リポジトリ修正(yaml-cpp) | 時間切れ | 520.3秒 | 12 | - | 211,676 / 25,475 | $0.0349 ＋不明最大$0.036 | DeepInfra |
| z-ai/glm-5.3 (high) | 端末スクリプト(urlooker) | エラー | 181.6秒 | 27 | - | 406,940 / 18,394 | $0.0897 | ModelRun, Wafer |
| z-ai/glm-5.3 (high) | リポジトリ修正(yaml-cpp) | 上限で停止 | 306.0秒 | 22 | - | 884,937 / 30,363 | $0.2004 | Cloudflare, Wafer |

| モデル | 合計費用 | 1課題あたり | 合格 |
|---|---|---|---|
| anthropic/claude-haiku-5.5 (high) | $0.0694 | $0.0347 | 0/2 |
| deepseek/deepseek-v4.1-flash (high) | $0.0379 | $0.0190 | 0/2 |
| openai/gpt-6-luna (high) | $0.0284 | $0.0142 | 2/2 |
| qwen/qwen4-35b-a3b (high) | $0.0302 | $0.0151 | 0/2 |
| xiaomi/mimo-v2.6-pro (high) | $0.0648 | $0.0324 | 0/2 |
| z-ai/glm-5.3 (high) | $0.2901 | $0.1451 | 0/2 |

この回の支出の合計：$0.5208（OpenRouter の報告値。推定と書いた行は単価からの計算）

止まった理由：
- anthropic/claude-haiku-5.5 / 端末スクリプト(urlooker)：RuntimeError: Bedrock returned an invalid response
- anthropic/claude-haiku-5.5 / リポジトリ修正(yaml-cpp)：RuntimeError: Bedrock returned an invalid response
- deepseek/deepseek-v4.1-flash / 端末スクリプト(urlooker)：RuntimeError: Bedrock returned an invalid response
- deepseek/deepseek-v4.1-flash / リポジトリ修正(yaml-cpp)：RuntimeError: Bedrock returned an invalid response
- xiaomi/mimo-v2.6-pro / 端末スクリプト(urlooker)：TimeoutError:
- xiaomi/mimo-v2.6-pro / リポジトリ修正(yaml-cpp)：TimeoutError:
- z-ai/glm-5.3 / 端末スクリプト(urlooker)：RuntimeError: Bedrock returned an invalid response
- z-ai/glm-5.3 / リポジトリ修正(yaml-cpp)：stopped before call 23: spent $0.2004 + unknown $0.0000 + worst next $0.0565 > cap $0.25
