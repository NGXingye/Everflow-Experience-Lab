# 代码契约

> 版本：v0.5.3 · 等级：L1
> 更新：2026-09-12
> 状态：active

---

## 架构与职责

cli 是唯一公开入口。contract_schema 解析 JSON；durable 提供原子写入、锁、快照与摘要；catalogs 解析并追加分域实例；hygiene 校验类别、过程记录协议、身份与索引；pipeline 校验阶段图。

story_pipeline 只编译单元计划、批次读包与 checkpoint，不读 current。story_run 按 current 授权父操作并锁写集，再调用 pipeline 或 publication。二者按「编译 / 授权门面」分工，名称已区分，不合并、不改名。

task_run 只保留兼容任务关（prepare/gate/act）。落盘原语已迁出，避免业务模块夹带基础设施。publication 管理正式收录与恢复。git_run 做分类提交、骨架副本，以及只向 schema 远端推送 main/framework；不写 current、不改用户身份、不 force、不重写历史。入口调服务，服务不回调入口。运行时不写故事、不替用户批准、不写 current。

## 编码规范

生产代码只在 runtime/，不得使用 test_ 前缀；测试只在 runtime/tests/ 且必须 test_ 前缀。运行记录在 runtime/runs，恢复日志在 runtime/publication_journal；二者不入库，但须符合声明路径与结构。

模块、函数、变量用 snake_case，类用 PascalCase。公开接口声明参数、返回类型、职责与副作用。解析错误不吞掉、不猜默认。业务限额只取 schema。复用唯一解析器与校验服务；禁止无调用价值的脚本。新增模块必须有职责、消费者和回归测试。

## 边界与错误

作者读包不含控制说明书，只能填指定槽。结果类别与退出码一起看：0 命令完成，2 输入错误，3 检查拒绝，4 写操作失败。故事阶段的 `--apply` 走 story-action，不是缺陷。诊断包含 code/path/location/action。

## 写入与恢复

父会话准备身份空槽与过程请求。计划文件与 catalog 在同一把锁内预检后提交；失败回滚须核对本次写入指纹。收录采用日志加提交标记。禁止为通过测试放宽上限、删除旧测试或重置记录。全套机检不等于文学验收。
