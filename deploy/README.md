# iAnime 生产部署

线上站点为 [anime.saop.cc](https://anime.saop.cc)。在 Arch 的 `~/ianime` 下运行独立 Compose 项目。Cloudflare Tunnel 只把这个域名送入 Caddy，未匹配的主机返回 404。Web 和 API 走容器网络，Caddy 和 PostgreSQL 的宿主机端口只监听回环地址。

## 发布包与数据

在 Linux 构建机按 CI 完成 Rust 和 Web 构建。用 `bash scripts/bundle-web.sh /path/to/new-build` 产生精简 Web 包，目标目录需要是新目录。通过 rsync 将 API、Web 包和校验文件传到发布目录并核验 SHA-256。

热门目录以 [Bangumi 官方归档](https://github.com/bangumi/Archive) 的 subject.jsonlines 为准。校验官方 ZIP 的 SHA-256 后，配合 [bangumi-data](https://github.com/bangumi-data/bangumi-data) 的 dist/data.json 生成。

```sh
python3 tools/import/popular.py dump.zip data.json popular.json
```

取动画条目中带日本标签、非成人、有首播年份的前 1,200 部。按想看、看过、在看、搁置、抛弃五项人数之和降序排列，同分按 Bangumi ID 排序。首发使用 2026-12-22 的归档。近期热度榜和评分排名不参与排序。目录与数据库分离，前端按 slug 合并，待匹配的条目可以追番，播放按钮只对已发布的有效分集显示。

## 目录与启动

- 项目根目录存放 compose.yaml、Caddyfile 和权限 600 的 .env。RELEASE 指向独立版本目录名。POSTGRES_PASSWORD 和 IANIME_ADMIN_TOKEN 分别使用独立随机值，均不写入代码。
- releases/$RELEASE 下放置 ianime-api、解压得到的 web 目录、popular.json，以及采集器 tools/import 和 apps/web/node_modules/hls.js/dist/hls.min.js。
- secrets 目录仅放当前隧道的 tunnel.json 和 tunnel.yml。配置采用 protocol 为 auto，credentials-file 为 /etc/cloudflared/tunnel.json，入口为 anime.saop.cc 到 http://caddy:80，末尾为 http_status:404。
- 执行 `docker compose config --quiet` 和 `docker compose up -d --wait`。先用带 Host 请求头的回环地址检验目录、可播详情和后台鉴权，再检查 tunnel 连接并绑定代理 CNAME。已有版本回滚时改回原 RELEASE，再执行 Compose 更新。数据库卷独立保留，结构不兼容时先检查迁移。
- 宿主机的 .venv 使用 tools/import/requirements.txt，需支持 Chromium 沙箱和对应 Playwright 浏览器。若使用离线依赖，可将按宿主机 Python ABI 解析的 wheel 内容放在版本下的 runtime，使用系统 Node。要复用现有的 Chromium，可在 .env 设置 IANIME_CHROMIUM 为已验证的可执行文件路径，浏览器沙箱始终启用。采集器从环境读取数据库地址，不在日志打印凭据。
- 将 collect.sh 和两个 systemd 单元放到项目根目录。通过 `systemctl --user link "$PWD/ianime-collect.service" "$PWD/ianime-collect.timer"` 和 `systemctl --user enable --now ianime-collect.timer` 启用。用 `journalctl --user -u ianime-collect.service` 和 receipts 下的两个游标跟踪进度。首集与整季补集独立轮转，每轮结束 5 分钟后再启动。浏览器实际解码、时长及跳转通过后才入库，目标每集两条独立线路。自动匹配跳过缺少映射、身份冲突和无法确认放送状态的条目。《葬送的芙莉莲》保留独立的 frieren.json 配置。
