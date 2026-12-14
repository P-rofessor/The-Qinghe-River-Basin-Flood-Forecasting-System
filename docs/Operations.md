# 部署与运维手册

## 首次启动
准备 Docker Engine 和 Compose v2，确保 8000 端口空闲，首次构建可访问镜像源与 Python 依赖源。在包含 compose.yaml 的目录用 cmd 执行以下命令。
~~~cmd
docker compose up --build -d
docker compose ps
curl -f http://127.0.0.1:8000/events
~~~
应返回四个场次。打开 http://127.0.0.1:8000/ 选择 event2 起报，默认参数峰值约 867.73 m³/s。接口页面为 /docs。仅向本机开放，签名为手填记录。

## 非容器运行
~~~cmd
python -m venv venv
venv\Scripts\python -m pip install -r requirements.txt
venv\Scripts\python -m pytest -q
venv\Scripts\python -m uvicorn service:app --host 127.0.0.1 --port 8000
~~~
使用 Python 3.12。保持单 worker，避免重复调度。默认数据库 forecast.sqlite，可在启动前设置 QINGHE_DB 为可写路径。首次启动建表，已有数据库增建 quality 表，旧产品保留。服务每秒检查到期任务，停机后仅补一次。演示结束请停止定时任务。

## 备份与恢复
Compose 数据库存放在 records 卷的 /state 下。停止服务后用唯一文件名备份，先验证再恢复。
~~~cmd
docker compose stop forecast
docker compose cp forecast:/state/forecast.sqlite ./qinghe-backup.sqlite
python -c "import sqlite3; print(sqlite3.connect('file:qinghe-backup.sqlite?mode=ro',uri=True).execute('pragma integrity_check').fetchone())"
docker compose start forecast
~~~
结果应为 ok。恢复前另存现库，停止服务，将确认有效的备份用 docker compose cp ./qinghe-backup.sqlite forecast:/state/forecast.sqlite 写回，再启动并核对产品数量、签发人和回放结果。本地模式停服后直接复制数据库。普通停服用 docker compose down，保留卷，勿加 -v。

## 排查
- 无法连接时运行 docker compose logs --tail 100 forecast，排查端口占用、数据卷权限和依赖下载。
- 422 请查看工作台入库质控及参数范围。上传文件必须保留教师模板列名，选对场次。
- 回放 409 请检查快照 model。用 git worktree add ../replay 提交号 检出历史版本，在副本数据库上运行，比较 service.MODEL 与快照。禁止改写指纹绕过检查。
- 推送断线后查询审计。多进程管道权限不足时自动切换线程池，集合图标明方式。
- 升级前备份数据库并记录 git rev-parse HEAD。回退时使用同版代码和升级前数据库副本。
