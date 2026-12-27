# ADR-006：大屏登录与鉴权（HMAC Cookie 会话，标准库自签）

- 状态：Accepted（M1.5）
- 背景：大屏此前无鉴权（POC 口径，ADR-001/005）；`/api/*` 与 SSE 对局域网完全开放。登录/会话/鉴权是用户明确要求补齐的能力（2026-12-27）。硬约束：浏览器 EventSource API 不支持自定义 header，**SSE 端点只能走 cookie 认证**（对比见 §候选）；大屏单文件零构建链路线已定（ADR-005），不引入 Next.js/Better Auth 之类框架。
- 候选：
  - A. FastAPI 官方教程方案（OAuth2 Password + JWT Bearer header）：SSE 不可用（EventSource 无 header），直接出局。
  - B. Grafana 式短时 cookie session（itsdangerous 签名/服务端会话）：starlette SessionMiddleware 需引入 itsdangerous 依赖，且默认每响应回写 cookie；Grafana 本身是 AGPL 生态。
  - C. EMQX Dashboard（JWT）：同样 header 导向，且依赖 EMQX 节点内验证。
  - D. Ontology-plus（NVIDIA Auto Ontology）方案（Better Auth + Next.js + Prisma 全家桶）：能力最全（SSO/API key/OAuth provider），但整套引入与「单文件零依赖大屏」冲突；**借鉴其登录页设计语言与浅色令牌体系**（见后果），不搬其技术栈。
  - E. 标准库 HMAC 自签 cookie + scrypt 口令散列：零依赖、可审计、SSE 天然兼容。
- 决策：E。`cloud/board/auth.py` 提供登录/登出/会话校验；口令用 `hashlib.scrypt`（标准库，内存难因子）存储在 JSON 用户文件（`SF_USERS_FILE`，默认 `data/board-users.json`，`.gitignore` 已覆盖 `data/`）；会话 cookie `sf_session` 为 `payload.signature`（payload=`exp:用户名:发行时间`，HMAC-SHA256 签名，`SF_SECRET` 环境变量或首次启动自动生成持久化）；默认有效期 12h。首次启动若无用户文件，自动创建 `admin` 账户并随机口令打日志（一次性 bootstrap，与 EMQX admin/public 同语义）。`SF_AUTH=off` 环境变量旁路全部门卫（本机开发/CI 复用现有 e2e，默认 on）。
- 后果：+ 零新依赖、SSE 兼容、e2e 通过 SF_AUTH=off 无需改动；− 自签 cookie 需自行负责时钟偏移与登出（会话不可撤销，只能等 exp 过期或换 SF_SECRET 全量失效）；− scrypt 参数固定（N=2^14, r=8, p=1，~100ms/次，登录频率低可接受）；若 M5+ 引入人在回路/多角色，再评估升级到数据库会话可撤销方案。登录页视觉对齐 Ontology-plus 真实截图（`docs/assets/qa-example.png` 像素实测：白 #FFFFFF 62.3% / zinc-100 #F4F4F5 / #18181B 文字 / NVIDIA 绿 #84B745 8.8%，light 占比 84.1%）：**浅色底** + NVIDIA 绿主按钮（白字、8px 圆角）+ 状态色体系（error/success/warning）+ 系统字体栈。2026-12-27 修正：首版误从其代码扒暗色令牌当作视觉（实为暗色模式 token），当日按参考截图改回浅色。

## 附：接口契约

- `POST /api/login` {username, password} → 200 `{"user": …}` + Set-Cookie `sf_session`（HttpOnly, SameSite=Lax, 12h）；401 凭证错误。
- `POST /api/logout` → 204，清 cookie。
- `GET /api/session` → 200 `{user}` 已登录；401 未登录。
- `/api/situation` `/api/alerts` `/api/events`：未登录 401（JSON）；`/` 静态页与 `/api/health` 保持匿名（健康检查/登录页本身可访问）。
- SSE `/api/events`：浏览器 EventSource 自动带同源 cookie，无需改动前端连接逻辑（withCredentials 不需要，同源）。
