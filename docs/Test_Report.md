# 验收测试报告

Windows、Python 3.12.7。执行 python -m pytest -q，18 项通过，0 项失败。FastAPI TestClient 的 httpx 弃用提示 1 条。测试使用独立 SQLite 数据库。

|测试文件|数量|输入与预期|实际|
|---|---:|---|---|
|data/tests/test_data_validator.py|5|正常、缺测、负值、乱序样例及严格模式|通过|
|test_model.py|7|四场单步和累计残差绝对值小于 1e-8 mm，零输入、指标换算及恒定入流|通过|
|test_workflow.py|1|同一流程检查上传、event4 黄金序列、切换及删除方案、校正、签发防重、回放、15 个成员与 S08 基准、定时和首页|通过|
|test_acceptance.py|5|异常入库不覆盖、校正不使用未来观测、删除和签名保护、SSE 事件内容、OpenAPI 一致性|通过|

默认 event2 实测计算峰值 867.7348 m³/s，产生警戒事件。event4 逐值对比 golden/event4.csv 的 Q率定 列。该文件来自一期，验证版本一致性。独立检验精度以实测列为参照，DC 0.999348、RMSE 2.9068 m³/s。未重新执行参数搜索。

## 部署验收清单
在空白测试卷执行 Compose 启动，再安装 Playwright 和 Chromium，运行 python browser_check.py。脚本会写入测试产品并以 CI 署名，请勿对真实记录执行。预期网页显示上传正常、洪峰 867.73、签发成功、回放一致、多进程分位图。工作流保存 results 下两张截图。

本地受限环境走线程池。容器构建、多进程分支、远程 CI、浏览器交互、跨网络 SSE 和卷恢复尚未实测。手工复核时另开工作台接收预警，切换方案并重启检查历史，再按运维手册备份恢复核对。
