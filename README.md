# QQ 群「合并聊天记录」采集器（已跑通）

抓取 QQ 群里以**聊天记录卡片**（合并转发 / 多消息，截图里“查看 9 条转发消息”那种）形式发出的记录，
展开成完整节点，导出 JSON / TXT / HTML / 媒体，并打包发给自己。

本机最终可用链路：

```
QQ 9.9.37-54395（便携副本）
  └─ winmm.dll 侧加载 + V8 编译钩子（SnowCat）
       └─ NapCat 4.18.42 运行时（OneBot 11 HTTP :3001）
            └─ collector.py（扫描 / 展开 / 导出 / 发送）
```

---

## 1. 为什么是这套

| 方案 | 结果 |
|---|---|
| 本机旧 NapCat（2025-11 构建，对应 QQ 9.9.22） | 注入后 QQ 直接退出。QQ 已升级到 9.9.36/37，DLL 注入通道失效 |
| Lagrange.OneBot（V1 nightly） | 能登录到签名阶段，但公共签名服务 `sign.lagrangecore.org/api/sign` 已 404（V1 已 sunset） |
| Lagrange V2 / Milky | 源码可用，但本机无 .NET SDK，且签名服务同样不可用 |
| LLOneBot / LuckyLillia 9.0.11 | NTQQ 原生包被 VMProtect 包裹，强制 `auth_token`（申请审核制），纯协议和桥接模式都过不去 |
| QQ 远程调试（CDP） | `--remote-debugging-port` 启动即退出 |
| **SnowCat（NapCat 4.18.42 + V8 通道）** | **成功**。QQ 9.9.37 内运行，OneBot HTTP 正常 |

SnowCat 的关键不是 DLL 注入，而是：
1. QQ.exe 静态导入 `WINMM.dll`，且它不在 KnownDLLs → 在 QQ 目录放同名代理 `winmm.dll`；
2. 代理 MinHook 掉 QQNT.dll 的 `v8::ScriptCompiler::Compile*`；
3. 命中 `app_launcher/index.js` 时把源码替换成引导脚本 + 原文；
4. 引导脚本 `import napcat.mjs`，NapCat 在 QQ 主进程内启动。

参考：
- SnowLuma: <https://github.com/TomyJan/SnowLuma>
- SnowCatQQ: <https://github.com/DandanLLab/SnowCatQQ>
- NapCatQQ: <https://github.com/NapNeko/NapCatQQ>
- LLOneBot: <https://github.com/LLOneBot/LLOneBot>

---

## 2. 本机部署（已完成）

目录：

```
F:\Projects\qq_crawl_and_poster\
  collector.py                 # 主程序
  config.json                  # OneBot 地址 + token
  out\group_<群号>\            # 采集结果
  vendor\snowcat\
    src\SnowCatQQ-main\        # SnowCat 源码
    qqportable\                # QQ 9.9.37 便携副本（1.2G）
      QQ.exe
      winmm.dll                # winmm-v8.dll 代理
      snowcat-boot.js
      napcat.mjs               # NapCat 4.18.42
      node_modules\            # express / ws 等
      static\                  # WebUI
      config\onebot11_<uin>.json
```

部署步骤（复现用）：

```powershell
# 1. 复制一份可写的 QQ（不要改 Program Files）
robocopy "C:\Program Files\Tencent\QQNT" "F:\Projects\qq_crawl_and_poster\vendor\snowcat\qqportable" /E

# 2. 放入 SnowCat 注入件（源码 release-tools/build 下）
copy winmm-v8.dll        qqportable\winmm.dll
copy snowcat-boot.js     qqportable\
copy napcat.mjs          qqportable\
xcopy /E /I webui-static qqportable\static

# 3. 禁用坏掉的调试 DLL（否则 wrapper.node 加载失败）
ren qqportable\versions\<ver>\resources\app\dbghelp.dll dbghelp.dll.disabled
ren qqportable\versions\<ver>\resources\app\dbgeng.dll  dbgeng.dll.disabled

# 4. 补 node_modules（express/ws）
copy 旧NapCat\node_modules  qqportable\node_modules  /E

# 5. 启动（-q 指定账号）
cd qqportable
.\QQ.exe --enable-logging -q 3372543343
```

启动后：
- 注入日志：`qqportable\nc-boot.log`，应看到 `injected` / `napcat imported ok`
- WebUI：`http://127.0.0.1:6099`，token 在 `qqportable\config\webui.json`
- OneBot HTTP：`http://127.0.0.1:3001`，token 在 `config.json`

> **账号必须在目标群里。** 本机三个账号中只有 `3372543343` 在群 `1127523449`；
> `1420286242`、`2175075194` 不是成员，`get_group_member_list` 为空、发消息报 110。
> 换账号：改 `-q <uin>`，并为该 uin 准备 `config/onebot11_<uin>.json`（仓库里已生成三份）。

---

## 3. 协议机制（NapCat 4.18.42 实测）

1. 合并聊天记录元素是 `multiForwardMsgElement`，OneBot 侧为：
   ```json
   {"type":"forward","data":{"id":"<消息 msgId>"}}
   ```
2. `get_forward_msg` 参数 `id` 或 `message_id`，返回 `data.messages` 节点数组。
3. 节点字段：`user_id`、`nickname`、`time`、`message_id`、`message`，嵌套转发在 `message` 里继续出现 `forward`。
4. 历史分页：
   - `message_seq=0` 取最新一页（依赖 AIO 首屏，群必须在最近会话/群列表里）；
   - 向上翻页用**最旧消息的 `message_id`** 作 `message_seq`，并带 `reverseOrder=true`；
   - 返回按时间升序，包含锚点本身，需按 `message_id` 去重。
5. `message_seq` 在新版 QQ 里是随机大整数，不能拿来排序或当锚点；用 `time` 排序、`message_id` 做锚点。
6. 图片 URL 带 rkey，有时效，采集时立即落盘。

---

## 4. 用法

```bat
:: 检查登录与群
python collector.py --group 1127523449 check

:: 扫描合并记录卡片（只列，不抓内容）
python collector.py --group 1127523449 --pages 250 --page-size 50 scan

:: 抓取全部（断点续跑，已成功的跳过）
python collector.py --group 1127523449 --pages 250 --page-size 50 collect

:: 打包成一个 zip 发给自己（默认当前登录账号）
python collector.py --group 1127523449 bundle

:: 逐条重新合并转发 + 每条一个 zip（量大时慎用）
python collector.py --group 1127523449 send --mode both --to 3372543343
```

输出：

```
out/group_1127523449/
  index.json
  records/<时间>_<消息ID>/
    record.json     # 原始节点
    record.txt      # 纯文本
    record.html     # 带图片的浏览页
    media/          # 图片/视频/语音/文件
  merged_records_1127523449.zip
```

---

## 5. 已知限制

- **发送者身份**：NapCat 4.18.42 展开后的节点 `sender` 统一是转发者（本次为 1094950020 / “QQ用户”），
  单条节点的原始发送者没有在 OneBot 层暴露；时间、内容、图片完整。
- 只能取到 QQ 服务器/本地缓存允许的历史。本次 250 页 × 50 条 = 12500 条，回溯到 2026-10-30，共 183 条卡片。
- 合并转发节点数多时（>100）发送会分片；图片重发依赖原 URL 或本地文件仍可读。
- 账号不在群里时：`get_group_member_list` 为空，`send_group_msg` 报 `result 110`，无法取任何历史。

## 6. 排错

| 现象 | 处理 |
|---|---|
| `nc-boot.log` 无 `injected` | winmm.dll 没放对、QQ 不是从便携目录启动，或 dbghelp/dbgeng 未禁用 |
| `Cannot find package 'express'` | 把 `node_modules` 复制到 `qqportable` |
| 3001 端口不监听 | 检查 `config/onebot11_<uin>.json` 的 `httpServers`，重启 QQ |
| `消息undefined不存在` | `message_seq` 传 0 且群不在 AIO；先让群出现在群列表/最近会话，或用成员账号 |
| 翻页只回 1 条 | 漏了 `reverseOrder=true` |
| `result 110` | 当前账号不在该群 |

---

## 7. 原样转发（推荐，不展开）

重建节点会把 QQ 原本一条消息里的多张图片拆成多条。正确做法是**转发原消息**：

```bat
:: 1. 扫描并导出卡片清单（含长 msgId）
python collector.py --group 1127523449 --pages 250 --json-out cards.json scan

:: 2. 按原消息整条转发（同一条消息的图片保持在一起）
python collector.py --group 1127523449 cards --cards cards.json --to 3372543343
```

依赖 `napcat.mjs` 里补的两个动作（本机已改，备份在 `napcat.mjs.bak`）：

- `forward_card {user_id, msg_id, group_id}`：用 `MsgApi.forwardMsg({chatType:Group, peerUid:group_id}, 目标, [长msgId])` 原样转发；
- `clear_self_msg {user_id, message_ids?}`：调用内核 `MsgService.deleteMsg` 做本地删除（QQ 对超过 2 分钟的 C2C 消息拒绝 `recallMsg`，只能本地删）。

> 注意：长 msgId 与短 `message_id` 的映射只在**当前进程**内有效；重启 QQ 后要重新 `scan` 才能再用短 ID。`forward_card` 直接用群号构造 peer，不依赖映射。
