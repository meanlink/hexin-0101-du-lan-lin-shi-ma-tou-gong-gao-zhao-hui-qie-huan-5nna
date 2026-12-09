# 渡栏

渡栏为临时渡运公告提供带地域来源和延迟的在线搜索。停航、临时码头和晚点候船通知由港区主管签发，北区查询点和东岸中继按各自收到的序列建索引。主查询点故障时，服务检查中继的连续性、滞后和新鲜探测，再决定是否切换。撤销令生效后，两条线路都不能发出旧公告。

## 港区值班

柳湾港区轮渡小组维护工作日跨河航线。此前值班员在两台公告主机之间手工换源，容易误把最新收到的页码当成连续水位，也难以判断故障中继最近一次更新时间。本服务消费有签章的港务通告和按边缘点组织的推送批次，向售票柜台和旅客返回当前可用来源、计划航次相符公告及复核所需序号。

| 账号/密码 | 权限 |
|---|---|
| viewer / viewer-demo | 按航线、预定时间和搜索词查公告，乘船前重验公告序号 |
| operator / operator-demo | 查看源水位、接收批次、探测检索副本、预审切换 |
| admin / admin-demo | 登记航线和码头、签发和撤销公告、确认切换 |

## 运行

Python 3.11.2 标准库即可运行。

```sh
python3 -m app seed
python3 -m app demo
python3 -m app commands --role operator
python3 -m app call regional-watermark --role operator --body '{"route":"WHARF-LINK","deployment":"EAST-EDGE"}'
python3 -m app call active-source --role operator --body '{"route":"WHARF-LINK"}'
python3 -m app call review-shift --role operator --body '{"review":"SHIFT-0615","route":"WHARF-LINK","sailing_at":1728289800,"queries":["floating willow floor","柳湾 临时 码头"]}'
python3 -m unittest -v
```

`demo` 在临时 SQLite 库里重放初始查询、错误传输签章、回退被拒、补齐中继、切入中继、撤单过滤和正式切换。API 使用 `python3 -m app api`。使用 `docker compose up --build --wait` 启动 API、网关、后台检修、数据库备份及审计进程，网关映射见 `.env.example`。

HTTP 接口登录 `POST /session` 后，使用授权头调用 `POST /commands/<命令>`。商用部署应设置独立的签名密钥和角色账户。更多操作见 [港区值班手册](docs/harbour-shift.md)。

## 持久化

SQLite WAL 分别记录港务上游、每个区域的连续副本水位及索引、探测记录、航线切换签单和换班复核回执。检索使用词频和覆盖度加权，先按航线和出勤时间筛选候选，再以当前权威公告状态拦截撤销或改版。多余空白和全角字符统一规范化，中文码头俗称内部空格不影响分词与排名。查询结果与换班复核都带 `coverage`，说明所供源是否已持有权威最新序列；源落后时缺失的公告不会被当作已提供。

业务代码位于 `domain/`，通用 HTTP、权限和存储运行时位于 `runtime/`。许可见 [LICENSE](LICENSE)。
