# 异地复印工单

## 网页办理

使用与原工作台相同的 UTF-8 HTML 和表单。清样页提供复印工单签发。`POST /reprint/orders` 接收 `proof`（原清样号）和 `sheet`（实际印张号）。成功返回 201 和领件页，印工可复制或下载工单带到印台。清样的原实涂不是恰好两笔时，返回 409 且不发工单。便携工单可读回工单号、清样号、印张号、行列数及按原应用序列出的两笔实涂。每笔含原号、色号和格范围。格坐标沿用原工作台的一基行列坐标。

印台入口为 `GET /reprint`。它提供载单、第二版办理、待核或错位提示及复印执查询。载入和核交使用印台自己的库，停掉持有清样的服务后仍可办。可以沿用 README 的运行方式为印台另开端口和数据库。用 `GET /reprint/receipts?receipt=...` 按复印执号查原件。印台在网页说明本台采用的核位规则。遇到 409 可按网页提示续办，已产生的实压仍按原号查证。底印依据随工单带到印台，新增核交只办第二版；一笔核交对应一次指定的第二版实压。

## 印台原始读数

`press.fixture` 模拟一台印机。它保存装夹和下压事实，接收印工带到点收页的边条号时可读对应原条。按印张号登记的纸面不动，改变的是第二版相对于纸面的装向。`N` 表示正装，`S` 表示从正装平面旋转半周。

| 夹具调用 | 原始读数与动作 |
| --- | --- |
| `initialize(db)` | 初始化或重开印台夹具。 |
| `mount(db, sheet, mark)` | 实际换夹。每次都有新夹号，同纸同向重装也另编号。 |
| `read_clamp(db)` | 读当前夹号、印张号、装向标。 |
| `strike(db, label=None)` | 对当时实装下压。返回实压号、印张号和本次随印的条记。可留空条记。给定相同条记仍是不同实压。 |
| `impressions(db)` | 列出原始实压，按实压号升序。 |
| `read_strip(db, number)` | 读送到的原边条，含条号、印张号、条记和随压印留下的装向标。条号与实压号各有自己的编号，边条没有实压号。未知条号无读数。 |
| `tray(db)` | 演练时从出纸托盘取条所用的条号列表。列表无压印顺序。边条可迟到或拿错，点收员以实际交来的条号办理。 |

演练可对印台库单独调用换夹，例如把印工已经打开核位页时的正装改为反装。实压和纸条读数由夹具产生，网页上填写的方向文字无需由现场相信。原始条号只是夹具读数入口，业务结果由新增网页给出。

## 印张样例

`samples/reprint-inputs.json` 可按原工作台方式登记成开班纸样。两种样例各从新纸样开始。先做 `base` 指定的整行蓝色试色，再添所选样例的 `guides`，确认 `second` 后签出清样。

在 `asymmetric` 中，正装的第二层落在第 2 格，反装落在第 3 格，两份纸看起来都是全蓝。合规的正装可交。读出正装后掉头，采用印前核位的印台应拒绝旧页下压。采用印后点收的印台可以留下反装实压，凭该笔边条核出错位并拒交。将同张纸另一笔的条或另一张纸的条交来，两者都不能为当前实压发执。边条缺失时显示待核。`symmetric` 的第二层跨中间两格，两种装向所得覆盖相同。

合规实压重交时复领原执。印台重开后，凭原执号可核对固定的原号、实压格和现场依据。

## 运行核验

沿用项目根目录的 `.pointwise-runtime.json`。完整核验从 `python3 -B check_project.py` 运行。清单中的 `verify` 应能核对实际办理结果，`demo` 应展示可查回的业务结果。服务只监听本机回环地址，启动参数沿用清单的地址和端口占位符。现有四格校样演示也可用 `python3 -B -m tests.test_day` 重跑。

## 本工程已实现的办理入口

校样台服务（`python3 -B -m desk.runtime --db workshop.sqlite3 serve --port 8000`）在清样页 `GET /proofs?proof=Q-1` 提供 `#reprint-order-form`，并新增：

- `POST /reprint/orders`：字段 `proof`（`Q-1` 或裸序号）、`sheet`（实际印张号）。清样恰有两笔出处时 `201` 返回领件页 `#reprint-order`，其 `data-ticket` 与 `#order-ticket` 文本是自包含便携工单（工单号、清样号、纸样、印张号、行列尺寸、按应用序两笔的原号/色号/格范围/回执）；笔数不是两笔返回 `409` 且不建单，清样不存在返回 `404`。
- `GET /reprint/orders?order=W-1`：在校样台库复领工单页。

印台是独立服务、独立数据库，可另开端口：

```sh
python3 -B -m reprint.runtime --db press.sqlite3 init --policy post
python3 -B -m reprint.runtime --db press.sqlite3 serve --port 8010 --policy post
# 印前核位印台把 --policy post 换成 pre；both 同台支持两种依据
```

印台网页与接口（均为 UTF-8 HTML，表单 `application/x-www-form-urlencoded`）：

- `GET /reprint`：印台首页，`#press-home`/`#press-rule` 的 `data-policy` 说明本台规则；提供载单 `#load-order`（`POST /reprint/load`，字段 `ticket`）、执查询 `#receipt-query`（`GET /reprint/receipts?receipt=RC-1`）、已载工单与已发执列表、当前夹具读数。
- `GET /reprint/orders?order=W-1`：工单办理台 `#press-order`，含固定两笔、`#clamp-reading`、`#impression-list`、`#strip-tray`、核位与核交表单。
- `POST /reprint/register`（字段 `order`）：读取 `press.fixture.read_clamp` 的本次装夹，按装向标计算第二层格并给 `#registration-result`（`data-verdict=aligned|misplaced`、`data-clamp-number`、`data-mark`、`data-actual-cells`）。
- `POST /reprint/check`（同义路径 `/reprint/submit`、`/reprint/accept`、`POST /reprint/receipts`）：字段 `order`、`impression`（实压号），印后点收给 `strip`（随纸边条号，同义 `strip_no`），印前核位给 `registration`（核位号 `H-n`）。成功新发 `201`、同实压同原依据复领 `200`，页面 `#receipt-result` 固定工单号、印张号、实压号、`data-second-cells`、`data-samples`（两笔原实涂号）、`data-basis-kind/ref/mark` 与采用规则。
- 任何核交失败返回 `409` 与 `#check-conflict`：`data-state=pending`（缺条/边条无读数/未装夹/重装后旧核位页）或 `misplaced`（覆盖逐格不符、核位已判错位）或 `mixed`（印张、边条、实压串件），均不发执；未知执号 `404`。
- 工单与执全部持久化在印台库；重启印台服务后 `GET /reprint/receipts?receipt=RC-n` 与工单台均可查回。

回归与演示：`python3 -B check_project.py` 含 `tests/test_reprint_workflow.py` 的 16 个端到端用例（两笔签发门槛、工单字段、独立库载单与校样台停机、印后错位/串件/待核/复领/重开、印前旧页失效与错位拦截、对称等效、票据与几何单元、路由契约）；`python3 -B -m tests.reprint_demo` 在临时库与环回服务上重放 asymmetric 印后/印前与 symmetric 三组场景并打印 `POINTWISE_SCENARIO`，退出码非零表示实际结果与期望不符。`.pointwise-runtime.json` 的 `demo` 已指向该演示；原 `tests.test_day` 回归仍由 `check_project.py` 与 `python3 -B -m tests.test_day` 保留。
