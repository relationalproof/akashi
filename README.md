# Akashi 証

Akashi 是用 Rattle 寫的 HTTP Router 概念驗證。核心問題是能不能讓編譯器檢查「第一個匹配的 handler 和它取得的路徑參數都正確」，再量出這個實作在本機處理 GET 請求的成本。

## 執行

使用 x86-64 Linux，並依照 [Rattle 建置指南](../rattle/rattle/README.md) 準備好 `../rattle/rattle/build/rattle`。Bazel 9.3.1 預設取用同目錄的 `bazel` 或 PATH 裡的版本。可以用 `BAZEL` 指定位置。

```sh
make run
```

程式只監聽 127.0.0.1，第一行會印出系統分配的 port。在另一個終端機把下方的 12345 換成該數字。按 Ctrl+C 停止服務。

```sh
curl -i http://127.0.0.1:12345/users/me
curl -i 'http://127.0.0.1:12345/users/42?tab=info'
curl -i http://127.0.0.1:12345/users/42/posts
curl -i http://127.0.0.1:12345/missing
```

[路由表](src/main.rt) 按註冊順序線性搜尋。每筆以固定前綴、匹配種類及 handler ID 表示。預設為 `overlap`，執行 `bazel-bin/akashi disjoint` 可切換另一組。

| overlap | disjoint | 回應 |
|---|---|---|
| `/` | `/` | Hello, Akashi! |
| `/health` | `/health` | ok |
| `/users/me` | `/me` | me |
| `/users/:id` | `/users/:id` | 原始 id |
| `/users/*` | `/files/*` | fallback |
| 其餘路徑 | 其餘路徑 | 404 和 not found |

`:id` 只接受非空的單一路徑段。萬用字元也匹配前綴本身和尾端斜線，例如 `/users` 與 `/users/`，但不匹配 `/usersX`。HTTP 層先移除 query。Router 直接借用輸入 bytes，保留百分比編碼，沒有做 URL 正規化。這個範例只支援末尾一個參數或萬用字元。

## 驗證範圍

[AnTT 規格](specs/Lib.antt) 用遞迴定義第一個符合條件的 handler 和擷取值。[Rattle 實作](src/router.rt) 用兩個迴圈做搜尋與斜線檢查。[迴圈不變量](proofs/Invariants.antt) 指出每次跳過不匹配的規則後，剩餘表的第一個匹配結果仍等於原表的答案。

對任意符合型別的路由表和路徑，`lookup` 的契約要求回傳值與規格一致，涵蓋命中、擷取內容與未命中的 `None`。四個核心函式都標了 `#[total]`，由一般 Bazel build 檢查終止與不 panic 的義務，並開啟 O3。HTTP 解析、狀態碼映射和執行緒行為靠測試檢查，沒有這些功能契約。

```sh
make test       # Rattle 單元測試
make mutations  # 在暫存副本修改三處行為，逐一確認證明失敗
make check      # 建置、單元測試、兩組 Akashi 與 Hono 的 HTTP 和路由比對
```

`make check` 使用 Python 3、Node.js 和 npm，會依 lockfile 安裝 Hono。測試也涵蓋反轉註冊順序、空路由表、跨段擷取、前綴邊界、缺少或重複 Host、過長 header、HTTP pipelining 與關閉連線。

**限本機可信測試流量。** [Rattle](../rattle/README.md) 是研究預覽，工具鏈存在已知限制。這裡使用簡化的 [HTTP/1.1 伺服器](src/http.rt)，每條 TCP 連線一個執行緒，支援 keep-alive，請求頭連同請求行最多 8192 bytes。只接受無 body 的 GET，拒絕 Content-Length 與 Transfer-Encoding。沒有 TLS、連線數上限或完整的 HTTP 相容性保證。

## 和 Hono 比較

```sh
make bench
# 可調整 CPU 編號、試驗輪數與輸出位置
make bench ARGS="--cpu 2 --clients-cpu 3-6 --rounds 3 --out /tmp/akashi.json"
```

另需 Go 1.22 以上和 taskset。可用 `GO` 指定 go 執行檔。預設把兩個伺服器依序固定在 CPU 5，Go client 用 CPU 8–13。請依機器調整，讓兩者分開使用實體核心。

- 每張表輪流請求靜態路徑、`/users/42`、多段萬用路徑與 `/missing`，各占四分之一。兩邊使用相同請求和預期回應。
- 純匹配測試先暖身 2 萬次循環，再測 100 萬次循環，共 400 萬次查找。比較 `lookup` 和 Hono 預設 `app.router.match`，累加第一個 handler 的 ID 並核對。只計匹配和迴圈成本。重複的短路徑有利於快取與分支預測。
- 重疊表讓 Hono 選用 TrieRouter，一次可能回傳多個匹配。Akashi 找到第一個就停止。分離表讓 Hono 選用 RegExpRouter，兩邊每次最多匹配一條規則。
- HTTP 測試使用 [Go client](bench/load.go) 透過 loopback 發送 GET，每條連線同時只有一個未完成請求，先暖身 1 秒，再量 2 秒。逐筆核對狀態碼與 body。延遲從寫出請求量到讀完回應，包含 client 解析成本。這是封閉迴路量測。
- 各跑五輪，交替兩邊的執行順序。每輪的兩個連線數共用同一次純匹配結果。輸出包含原始資料與各指標的中位數，p99 是五個單輪 p99 的中位數。
- HTTP 比較包含 Node.js adapter、框架工作量、執行緒排程和不同的預設回應標頭。結果僅適用於這兩個小型 GET 範例。

[實測摘要](bench/RESULTS.md) · [原始數據](bench/results.json) · [測試流程](bench/run.py) · [Hono 程式](bench/hono.mjs)
