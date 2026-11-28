# 实验室协作约定

> 版本：v0.6.4 · 等级：L0
> 更新：2026-11-28
> 状态：active

---

## 启动

工程边界：Lab 负责小说创作、生产流程及其输出数据契约。后台页面、接口、业务逻辑、测试和部署只在独立的 Everflow Experience backend 工程内处理。在 Lab 会话遇到跨工程需求，仅执行属于 Lab 的部分，用对话交代后台所需的数据路径和字段；禁止跨目录修改后台，或在 Lab 任何位置生成后台补丁、安装脚本、压缩包等交付物。

先读 current，再只查当前入口；生产操作由父会话按 control/runtime_interface.md 装箱。角色只读编译包，不递归加载索引或来源表。`runtime/user.md` 只给用户读，默认不打开。Git 只经 `runtime/cli.py --git-action`：按模块提交；`remote`/`push` 只绑定 schema 里的 origin，只推 main 与 framework，不改用户身份，不 force。用户指令优先；未经明确授权不读写原工程，不推进其游标。

父会话冷启动先读根 current.json。遇到写作阶段 awaiting_user_review，运行 `python runtime/cli.py --signal`，打开 entry 指向的单元工作单。author_revision 为空时按 next_action 等待读稿决定；有值时核对范围、预期改动、验收效果和工作单里的作者授权，按 control/production_flow.md 接手。

## 协作

编辑 MD 前读 document_contract，改代码另读 code_contract。schema 定义规则；registry 登记稳定控制面、文件族与域入口；实例只入分域 assets。测试在 runtime/tests。current 只由父会话写，统一用 durable.atomic_json 更新，采用 UTF-8、两空格缩进和末尾换行。用户对话不要求填 KV；讨论、执行、批准须区分。

本轮仅补齐工程骨架与运行时，完成即停，不填新设定、大纲或正文。保留用户改动、认可样稿与来源。章级保存不是用户交接；全单元才是独立阅读范围。作者不得自审；声明独立实例必须属实。

JSON 是父会话和代码的控制面，写手只填内容槽。结构通过不证明文学质量；未经用户接受不得正式收录。未知输入、指纹或写集冲突停止，修复遵循 protocol，不临时加预算或清记录。
