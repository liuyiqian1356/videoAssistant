# license-mvp/server

卡密激活/校验后端，Go 标准库实现，无第三方依赖，无需数据库服务（JSON 文件 + 文件锁）。

## 接口

### `POST /api/redeem`

首次激活。

请求：
```json
{"card": "AB3K-7F2M-QX9P-2R4T", "machine_id": "<客户端生成的 32~64 位十六进制机器码>"}
```

成功响应：
```json
{"ok": true, "token": "<签名令牌>", "message": "激活成功"}
```

失败响应（`ok:false`，`message` 为可直接展示给用户的中文提示）：卡密不存在 / 卡密已被吊销 / 卡密已过期 / 该卡密已在其他设备激活。

同一张卡在**同一台机器**上重复调用 `redeem`（例如重装系统后重新安装软件）会再次成功并拿到新 token，不会报错。

### `POST /api/verify`

后台静默复查，建议客户端每次启动、以及每隔几小时调用一次。

请求：
```json
{"machine_id": "...", "token": "<上次 redeem/verify 拿到的 token>"}
```

响应：
```json
{"status": "ok" | "revoked" | "expired" | "invalid", "token": "..."}
```

- `ok`：附带刷新后的新 token，客户端应覆盖本地保存的旧 token。
- `revoked` / `expired`：服务器端主动吊销或自然到期，客户端应锁定功能并提示用户。
- `invalid`：token 损坏、机器码不匹配，或签名校验失败。

**客户端如果连不上服务器（DNS 失败/超时/网络不可用），不要把它当成上面任何一种状态**——那是客户端本地要处理的"离线"情况：已经激活过的用户，断网不应该被锁死，直到下次联网时服务器主动返回 `revoked`/`expired`。这个约定在 `client/app/license/client.py` 里实现。

## 本地运行

```bash
export LICENSE_SECRET=$(openssl rand -hex 32)   # 签名密钥，丢了的话所有已发出的 token 全部失效，相当于强制所有人重新激活
export LICENSE_DB_PATH=./data/licenses.json
go run ./cmd/server
```

## 生成/管理卡密

```bash
# 生成 10 张 30 天卡
go run ./cmd/admin -op=gen -plan=30d -count=10 -note="2026-10 淘宝店铺批次"

# 生成 5 张永久卡
go run ./cmd/admin -op=gen -plan=lifetime -count=5

# 吊销一张卡（比如发现被盗刷/退款）
go run ./cmd/admin -op=revoke -code=AB3K-7F2M-QX9P-2R4T

# 查看全部卡密状态
go run ./cmd/admin -op=list
```

admin 和 server 可以同时跑，两边都通过文件锁安全地读写同一个 JSON 文件。

## 浏览器管理后台

当前 ECS 管理后台：<https://120.27.187.66/admin/>。首次启用应用内登录时，初始超级管理员密码位于服务器数据目录的 `admin-initial-credentials.txt`（权限 `600`）；首次登录后自动删除。不要把初始密码提交到仓库或发给客户。

请通过上述网址访问后台。`cmd/adminweb/dashboard.tmpl` 是服务端模板源文件，直接在浏览器中打开会看到未替换的 `{{...}}` 标记。

后台增加应用内账号登录和角色权限：超级管理员可配置内置 AI、添加/停用管理员、调整管理员累计发卡配额；普通管理员只能生成并管理自己创建的卡密，不能查看其他管理员的记录或内置 AI 配置。卡密配额按累计创建数计算，吊销的卡密仍占用额度，避免重复发卡绕过限额。管理员可以修改自己的密码。

首次启动且没有账号时，系统自动创建 `superadmin` 初始账号，并将随机密码写入数据目录下权限为 `600` 的 `admin-initial-credentials.txt`；超级管理员首次成功登录后该文件自动删除。也可以在首次启动前设置 `LICENSE_ADMIN_BOOTSTRAP_USERNAME` 和至少 9 位且同时包含英文字母和数字的 `LICENSE_ADMIN_BOOTSTRAP_PASSWORD`。请先安全保存初始密码。后台可按 30 天、365 天、永久套餐批量生成卡密，按卡密、备注、机器码搜索，筛选状态和套餐，查看激活与到期情况，吊销卡密，以及导出可见范围内的卡密为 CSV。吊销即时写入服务端；已激活客户端会在下一次联网校验时收到吊销状态。

后台是独立的 `adminweb` 进程，只监听 `127.0.0.1:8788`，与授权服务共用 JSON 数据库。Nginx 终止 HTTPS 并反向代理，账号登录由应用内会话、PBKDF2-SHA256 密码哈希、HttpOnly/SameSite Cookie、CSRF 令牌及失败次数限制保护。修改密码或停用账号后，关联会话立即失效。管理员和卡密记录共同存入该 JSON 数据文件并通过现有文件锁写入。

部署文件：`deploy/license-adminweb.service`、`deploy/nginx-ip-https.conf`。后续改用域名时，需更新 Nginx 的站点地址与 TLS 证书。

## 部署到你的云服务器（阿里云/腾讯云 VPS）

1. 在本机交叉编译 Linux 二进制（不需要在服务器上装 Go）：
   ```bash
   GOOS=linux GOARCH=amd64 go build -o server-linux-amd64 ./cmd/server
   GOOS=linux GOARCH=amd64 go build -o admin-linux-amd64 ./cmd/admin
   ```
2. 上传到服务器 `/opt/license-server/bin/`。
3. 装 [Caddy](https://caddyserver.com/docs/install)（一个命令：`sudo apt install caddy` 或官方脚本），用 `deploy/Caddyfile` 把你的域名解析到服务器后，Caddy 会自动申请并续期 HTTPS 证书，不需要手动管证书。
4. 按 `deploy/env.example` 建 `/etc/license-server/env`（`chmod 600`，填入 `openssl rand -hex 32` 生成的密钥）。
5. 把 `deploy/license-server.service` 放到 `/etc/systemd/system/`，`systemctl enable --now license-server`。
6. `curl https://license.yourdomain.com/healthz` 应该返回 `ok`。

## 后续扩容路线（现在不用做）

当前存储是单文件 JSON + 文件锁，对卡密激活这种量级（几千~几万张卡、每天零星激活/复查请求）完全够用，优点是零运维成本。如果以后单台服务器撑不住了，把 `internal/store` 换成 Postgres 或 SQLite 即可，`internal/api` 和客户端完全不用动——这是故意这么分层的。

## 内置 AI 模型

在 `/admin/ai` 配置文字和图片模型。配置文件默认位于授权数据库同目录 `ai-models.json`，只在服务端保存 Key。详细说明见 `../docs/内置AI模型配置-20261106.md`。客户端个人 Key 按文字/图片分别优先，未填写时才使用授权转发。
