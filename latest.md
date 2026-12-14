## Hone オフライン試験の結果

| モデル | 課題 | 結果 | 解答時間 | 呼び出し回数 | ファイル操作 | 入力 / 出力トークン | 費用 | 提供元 |
|---|---|---|---|---|---|---|---|---|
| openai/gpt-6-luna (high) | 端末スクリプト(urlooker) | 合格（6/6） | 92.1秒 | 11 | 45 | 111,947 / 14,116 | $0.0116 | OpenAI |
| openai/gpt-6-luna (high) | リポジトリ修正(yaml-cpp) | 不合格（0/24） | 139.4秒 | 10 | 37 | 278,857 / 17,304 | $0.0173 | OpenAI |
| openai/gpt-6-luna (high) | 端末スクリプト(urlooker) | 合格（6/6） | 53.2秒 | 11 | 38 | 132,001 / 7,626 | $0.0079 | OpenAI |
| openai/gpt-6-luna (high) | リポジトリ修正(yaml-cpp) | 合格（6/6） | 141.9秒 | 10 | 34 | 338,172 / 16,987 | $0.0197 | OpenAI |
| openai/gpt-6-luna (high) | 端末スクリプト(urlooker) | 不合格（0/6） | 69.3秒 | 10 | 40 | 111,487 / 9,700 | $0.0091 | OpenAI |
| openai/gpt-6-luna (high) | リポジトリ修正(yaml-cpp) | 合格（6/6） | 77.1秒 | 9 | 30 | 224,872 / 9,772 | $0.0122 | OpenAI |
| openai/gpt-6-luna (medium) | 端末スクリプト(urlooker) | 不合格（0/6） | 36.0秒 | 9 | 30 | 86,565 / 4,695 | $0.0057 | OpenAI |
| openai/gpt-6-luna (medium) | リポジトリ修正(yaml-cpp) | 不合格（rejected (patch_apply_failed)） | 50.1秒 | 10 | 20 | 217,125 / 6,816 | $0.0101 | OpenAI |
| openai/gpt-6-luna (max) | 端末スクリプト(urlooker) | エラー | 137.3秒 | 10 | - | 154,036 / 21,518 | $0.0159 | OpenAI |
| openai/gpt-6-luna (max) | リポジトリ修正(yaml-cpp) | エラー | 289.6秒 | 11 | - | 361,837 / 45,471 | $0.0364 | OpenAI |
| openai/gpt-6-luna (low) | 端末スクリプト(urlooker) | 不合格（0/6） | 18.0秒 | 8 | 20 | 55,554 / 2,795 | $0.0035 | OpenAI |
| openai/gpt-6-luna (low) | リポジトリ修正(yaml-cpp) | 不合格（3/16） | 13.5秒 | 8 | 11 | 89,251 / 797 | $0.0042 | OpenAI |

| モデル | 合計費用 | 1課題あたり | 合格 |
|---|---|---|---|
| openai/gpt-6-luna (high) | $0.0778 | $0.0130 | 4/6 |
| openai/gpt-6-luna (medium) | $0.0158 | $0.0079 | 0/2 |
| openai/gpt-6-luna (max) | $0.0523 | $0.0261 | 0/2 |
| openai/gpt-6-luna (low) | $0.0077 | $0.0039 | 0/2 |

この回の支出の合計：$0.1536（OpenRouter の報告値。推定と書いた行は単価からの計算）

止まった理由：
- openai/gpt-6-luna / 端末スクリプト(urlooker)：RuntimeError: Bedrock returned an invalid response
- openai/gpt-6-luna / リポジトリ修正(yaml-cpp)：RuntimeError: Bedrock returned an invalid response
