# 正式正文域

> 版本：v0.1.0 · 等级：L1
> 更新：2026-09-10
> 状态：skeleton

---

## 职责与读序

这里只存经明确接受并提升的正式正文。阅读或连续性核验按目录清单定位；仅父会话或明确签署者可写入。

## 稳定目录

正式章节身份与顺序由 [catalog.json](catalog.json) 预留结构管理；当前没有章节 ID 或条目，目录不是全局 registry 的替代品。

未来每条目录记录只含 `chapter_id`、`order`、`path`；身份和顺序分别唯一，路径必须指向登记的正式正文。排序改变不改变身份，标题留在正文，不在目录重复。

<!-- GENERATED_FILE_LIST:START -->
- [assets.json](assets.json)：book 域实例登记与有界分片入口
- [catalog.json](catalog.json)：正式章节稳定身份与顺序目录
<!-- GENERATED_FILE_LIST:END -->

## 待初始化文件族

<!-- GENERATED_FAMILY_LIST:START -->
- `book/chapters/{chapter_id}.md`（prose / L3）：catalog 已分配稳定身份和顺序且候选已明确接受。
<!-- GENERATED_FAMILY_LIST:END -->
