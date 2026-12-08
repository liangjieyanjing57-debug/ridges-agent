## Hone オフライン試験の結果

| モデル | 課題 | 結果 | 解答時間 | 呼び出し回数 | ファイル操作 | 入力 / 出力トークン | 費用 | 提供元 |
|---|---|---|---|---|---|---|---|---|
| minimax/minimax-m4 (high) | 端末スクリプト(urlooker) | エラー | 2.6秒 | 1 | - | 0 / 0 | $0.0000（推定） | - |
| minimax/minimax-m4 (high) | リポジトリ修正(yaml-cpp) | エラー | 0.7秒 | 1 | - | 0 / 0 | $0.0000（推定） | - |
| moonshotai/kimi-k3 (high) | 端末スクリプト(urlooker) | 不合格（0/6） | 161.6秒 | 20 | 41 | 294,748 / 22,763 | $0.5538 | Nebius, Parasail |
| moonshotai/kimi-k3 (high) | リポジトリ修正(yaml-cpp) | エラー | 19.1秒 | 10 | - | 120,030 / 1,012 | $0.0420（推定） | Makora, Sail Research |

| モデル | 合計費用 | 1課題あたり | 合格 |
|---|---|---|---|
| minimax/minimax-m4 (high) | $0.0000 | $0.0000 | 0/2 |
| moonshotai/kimi-k3 (high) | $0.5958 | $0.2979 | 0/2 |

この回の支出の合計：$0.5958（OpenRouter の報告値。推定と書いた行は単価からの計算）

止まった理由：
- minimax/minimax-m4 / 端末スクリプト(urlooker)：HTTPStatusError: Client error '404 Not Found' for url 'https://openrouter.ai/api/v1/chat/completions' For more information check: https://developer.mozilla.org/en-US/docs/Web/HTTP/Status/404
- minimax/minimax-m4 / リポジトリ修正(yaml-cpp)：HTTPStatusError: Client error '404 Not Found' for url 'https://openrouter.ai/api/v1/chat/completions' For more information check: https://developer.mozilla.org/en-US/docs/Web/HTTP/Status/404
- moonshotai/kimi-k3 / リポジトリ修正(yaml-cpp)：HTTPStatusError: Client error '402 Payment Required' for url 'https://openrouter.ai/api/v1/chat/completions' For more information check: https://developer.mozilla.org/en-US/docs/Web/HTTP/Status/402
