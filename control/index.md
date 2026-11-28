# 控制域

> 版本：v0.3.0 · 等级：L1
> 更新：2026-09-11
> 状态：active

---

## 读序

先读本页，再读文档契约。阶段契约只在点名后读取唯一一篇。这里不替代全局规则，也没有局部例外。

新建 Markdown 文档时，运行 `python runtime/cli.py --show-template <type>`。模板类型定义在 `control/schema.json` 的 `types` 中。

## 本级文件

<!-- GENERATED_FILE_LIST:START -->
- [code_contract.md](code_contract.md)：代码目录、接口与错误契约
- [document_contract.md](document_contract.md)：文档结构、命名与准入
- [pipeline.json](pipeline.json)：唯一生产阶段目录
- [production_flow.md](production_flow.md)：整单元生产与长线接续
- [protocol.md](protocol.md)：最小生产协议
- [runtime_interface.md](runtime_interface.md)：父会话运行操作与自然对话映射
- [schema.json](schema.json)：唯一机器结构契约
- [index.md](stages/index.md)：阶段契约导航
<!-- GENERATED_FILE_LIST:END -->
