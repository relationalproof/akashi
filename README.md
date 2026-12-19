# Akashi 証

Akashi 是用 Rattle 寫的 HTTP 框架原型。路由器會保留註冊順序，用壓縮二元 Radix Tree 縮小搜尋範圍。Rattle 與 AnTT 檢查建樹及查找結果是否符合線性匹配規格，包含第一個 handler 的 ID、擷取內容及未命中。

**只供本機可信測試流量使用。** [Rattle](../rattle/README.md) 是研究預覽，工具鏈有已知限制。Akashi 只處理 HTTP/1.1 無 body 的 GET，沒有 TLS，也沒有驗證完整 HTTP 協定。

## 快速開始

使用 x86-64 Linux，依 [Rattle 建置指南](../rattle/rattle/README.md) 準備好 `../rattle/rattle/build/rattle`。預設使用同目錄的 Bazel 或 PATH 中的版本，可用 `BAZEL` 覆寫。這裡測試的 Bazel 為 9.3.1。

```sh
make build
bazel-bin/akashi demo
```

程式監聽 127.0.0.1，第一行印出系統分配的 port。在另一個終端機把 12345 換成該數字。按 Ctrl+C 停止服務。

```sh
curl -i 'http://127.0.0.1:12345/api/42?tab=info'
curl -i http://127.0.0.1:12345/api/blocked
curl -i http://127.0.0.1:12345/users/42/posts
```

第一個請求回傳 `{"id":"42","path":"/api/42"}`，第二個由 middleware 提前回傳 403，第三個命中萬用路由。

## 寫一個 GET handler

以下是 [範例程式](src/main.rt) 使用的 API。框架目前與範例放在同一個 Rattle crate。

```rattle
let mut app = app::App::new();
app.use_middleware(|c, next| {
    if c.path == "/api/blocked" {
        let mut denied = c.json(&[("error", "denied")]);
        denied.status = 403;
        return denied;
    }
    next.run(c)
});
app.get("/health", |c| c.text("ok"));
app.get("/api/:id", |c| c.json(&[("id", c.param("id").unwrap()), ("path", c.path)]));
let service = app.compile();
runtime::serve(&service)
```

- [App](src/app.rt) 接受靜態 pattern 與函式指標，可傳不擷取外部變數的 closure。無效 pattern 會在註冊時 panic。只支援末尾一個命名參數或萬用字元。
- `:id` 匹配單一非空路徑段。`/users/*` 也匹配 `/users` 與 `/users/`，但不匹配 `/usersX`。用 `c.param("*")` 取得萬用字元擷取值。HTTP 層會先移除 query，保留百分比編碼。
- Middleware 全域生效，也包住 404。按註冊順序進入、反向退出，`next.run(c)` 消耗當前的 Next。直接回傳 Response 可以停止後續處理。
- [JSON helper](src/json.rt) 支援字串鍵值物件，會跳脫引號、反斜線與控制字元。尚未提供巢狀物件、數字或請求 body 解析。

## 路由器與執行環境

[規格](specs/Lib.antt) 以 `first` 定義第一筆匹配的答案。[建樹](src/router.rt) 跳過共同位元，每次選取可區分前綴的位元。短前綴會留在左右兩邊，兩個子表都保留原順序。候選數不超過四、沒有可區分的位元、複製量超過四分之一，或到達深度上限時，葉節點改用線性搜尋。應用程式設定最大深度 64。

[AnTT 證明](proofs/Lib.antt) 說明匹配前綴與請求在受約束位元上必然一致，依此分流不會漏掉第一個匹配。結合[迴圈不變量](proofs/Invariants.antt)，`build` 的契約涵蓋任意符合型別的路由表、深度及路徑，`search` 的契約則要求查找實作與樹的求值規格一致。核心函式使用 `#[total]`。驗證依賴 Rattle 的工具鏈與資源假設，未涵蓋 pattern 解析、middleware、JSON、HTTP 或排程的功能正確性。

[Runtime](src/runtime.rt) 使用單執行緒、level-triggered epoll 與非阻塞 TCP。每次最多讀取 8192 bytes，完整請求可用 keep-alive 與 pipelining。寫入阻塞時只監聽可寫事件，保留未送完的部分。每秒檢查一次，清理閒置滿 10 秒的連線。拒絕 fd ≥ 4096 的新連線，未處理系統資源耗盡時的持續服務。請求行和 header 合計上限 8192 bytes，拒絕 Content-Length 與 Transfer-Encoding。

## 測試

```sh
make test       # Rattle 單元測試
make check      # 建置、單元、四個 HTTP 伺服器的回應比對、socket 回歸測試
make mutations  # 暫存副本中逐一改錯，確認六個變體都被證明檢查拒絕
make verify     # 上述檢查加上四種規模的逐鍵比對
```

`make check` 需要 Python 3、可用的 Rust 2024 工具鏈、Node.js 和 npm。第一次執行會使用 lockfile 安裝 Hono 和 Bun，並編譯 Axum。可用 `CARGO` 指定執行檔。測試涵蓋 [Radix 邊界](src/radix_tests.rt)、[優先權與擷取](src/main.rt)、[middleware](src/app.rt)、[JSON 跳脫](src/json.rt)、[連線生命週期和背壓](tests/runtime.py) 與 [證明回歸](tests/mutations.py)。

## 效能測量

[四方比較](bench/comparison.md) · [每輪數據](bench/comparison.json) · [路由規模](bench/scale.json) · [初版線性路由基準](bench/RESULTS.md)

```sh
make scale
make bench ARGS="--warm-ms 750 --measure-ms 1250"
python3 bench/report.py > bench/comparison.md
```

使用 taskset 和 Go 1.22 以上版本，可用 `GO` 覆寫路徑。預設將各伺服器輪流固定在 CPU 5，[Go client](bench/load.go) 使用 CPU 8–13。可用 `ARGS="--cpu 2 --clients-cpu 3-6"` 調整 HTTP 測量，規模測試只需指定 `--cpu`。重跑會更新對應的 JSON。只想試跑時，可在 `make bench` 的 ARGS 加上 `--out /tmp/akashi.json`。

| 順序 | overlap（make run 預設） | disjoint | 回應 |
|---|---|---|---|
| 1 | `/` | `/` | Hello, Akashi! |
| 2 | `/health` | `/health` | ok |
| 3 | `/users/me` | `/me` | me |
| 4 | `/users/:id` | `/users/:id` | 原始 id |
| 5 | `/users/*` | `/files/*` | fallback |
| 未命中 | 其他 | 其他 | 404 和 not found |

- [比較流程](bench/run.py) 每輪輪換執行順序。靜態命中、參數命中、多段萬用命中、404 各約四分之一。每條連線同時只有一個未完成請求，逐筆核對狀態碼和 body，延遲包含 client 讀取與解析。各組的 p99 為單輪 p99 的中位數。
- [Hono](bench/hono.mjs) 使用 Node adapter 或 Bun.serve。純匹配比較預設的 `app.router.match` 與 Akashi 的 `search`，用第一個 handler ID 累加校驗。重疊表讓 Hono 選用 TrieRouter，需要收集多個匹配。分離表使用 RegExpRouter。Akashi 都只取第一個匹配項。
- [Axum](bench/axum/src/main.rs) 使用單執行緒 Tokio。Axum 不允許參數與萬用規則共用同一層，重疊組改由 fallback_service 處理萬用路徑。兩組都為裸前綴及尾斜線補上明確路由。Axum 僅比較 HTTP。
- 伺服器都使用相同請求及預期狀態碼和 body，支援的協定功能、回應標頭和執行環境不同。數字只代表本機短 GET 負載。純匹配重複使用少量短路徑，容易受快取和分支預測影響。
- [規模測試](src/scale.rt) 只比較 Akashi 內部的兩種演算法。每個規模都先核對所有已註冊的固定路徑，再對 128 筆請求反覆測量，其中四分之一為未命中。這組結果不能外推到大量重疊或動態路由。
