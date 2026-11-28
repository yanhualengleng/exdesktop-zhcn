# exDesktop 简体中文汉化 + Clash 代理

给 [exDesktop](https://github.com/metawka/exDesktop)（基于 Telegram Desktop 的第三方 Windows 客户端）
用的简体中文语言包，以及一个把它接进 Clash 代理的一键脚本。

- **9993 条**中文词条，覆盖官方 `lang.strings` 全部 **9788** 个键，额外覆盖 exDesktop 私有
  `lng_exd_*` / `lng_extera_*` **1178** 个键，以及 `cloud_lng_*` 云语言包键
- **0 个英文兜底**：每个键都有中文
- 语言包**直接写进加密的 `tdata`**，启动即中文，不用手动导入、不用点对话框
- 代理写进应用的加密设置，启动即生效，不留确认框

语言包大小 654,503 字节，远低于客户端 1 MiB（`kLangFileLimit = 1024 * 1024`）的加载上限。

---

## 快速开始

```powershell
git clone https://github.com/yanhualengleng/exdesktop-zhcn.git
cd exdesktop-zhcn
python relocalize.py
```

`relocalize.py` 会：拉取官方最新中文 → 合并 exDesktop 私有词条 → 校验格式 → 写入 `tdata`。
完成后重启 exDesktop 即界面全中文、走代理。

只想重新生成语言包、不动客户端：

```powershell
python relocalize.py --build-only
```

改代理地址：

```powershell
python relocalize.py --host 127.0.0.1 --port 7897 --protocol socks5
```

---

## 更新之后怎么重新汉化

这是本项目最关键的部分。exDesktop 升级会做两件事：替换 `Telegram.exe`，以及**可能重置
`tdata` 里的语言包缓存**。所以每次更新后重跑一次即可：

```powershell
python relocalize.py
```

它每次都**从头重建**语言包，因此：

| 更新带来的变化 | 本项目如何处理 |
|---|---|
| 新增界面条目 | 官方语言包同步更新，`relocalize.py` 自动拉到并合并 |
| 新增 exDesktop 私有键 | `lang/exd_translations.json` 里没有的走英文，见下方「补译」 |
| `tdata` 被重置 | 重新写入语言包文件 + 重新挂到设置里 |
| 语言键被删除 | 重建时自然丢弃，不会留下死键 |

脚本幂等，重复运行结果一致。

### 补译新出现的私有键

exDesktop 每次大版本可能加几个 `lng_exd_*` 键。`relocalize.py` 会打印
`English fallback: N`，N 就是没译到的数量。补法：

1. 从新版 `Telegram/Resources/langs/lang.strings` 里筛出 `lng_exd_` / `lng_extera_` 开头的新键
2. 往 `lang/exd_translations.json` 里加一行 `"键名": "中文"`
3. 重跑 `python relocalize.py`

### 不想用脚本时：手动导入

生成好的语言包可以直接当普通 `.strings` 用：

1. exDesktop → 设置 → 语言 → 选择 `lang/zh_CN.strings`
2. 重启

客户端会把文件内容缓存进 `tdata`，**之后改文件内容重启也会自动重载**
（`Lang::Instance::fillFromSerialized` 里比对内容哈希后走 `fillFromCustomContent`）。
文件名必须保留 `_zh_CN.` 后缀，客户端靠它决定复数规则
（`PluralCodeForCustom` 的正则 `_([a-z]{2,3}_[A-Z]{2,3}|\-[a-z]{2,3})?\.`）。

---

## 代理

`deploy.py` 把代理写进 `Core::SettingsProxy`，等价于在界面里「连接类型 → 代理 → SOCKS5」：

```
127.0.0.1:7897   socks5   模式 = Enabled
```

选 SOCKS5 是因为 Clash 的混合端口同时讲 HTTP 和 SOCKS5，而 SOCKS5 分支在客户端里走
`TcpConnection` + `QNetworkProxy::Socks5Proxy`，对 Telegram 的 MTProto 流量最稳。
想用 HTTP 就加 `--protocol http`。

写入位置是 `dbiApplicationSettings` 里的 proxy 字段，不是 extera 插件的 `exd_proxies.json`。
后者只是给 exteraGram 插件用的 Python 桩，不影响客户端真实出网。

验证生效：

```powershell
Get-NetTCPConnection -State Established |
  Where-Object { $_.RemotePort -eq 7897 } |
  Select-Object LocalPort, RemoteAddress, RemotePort, OwningProcess
```

Telegram.exe 的所有连接都应该指向 `127.0.0.1:7897`。

---

## 工作原理

`tdata` 里的设置与语言包都是加密的，格式来自 Telegram Desktop 的本地存储层：

```
文件   = "TDF$" + int32(AppVersion) + <QDataStream 内容> + md5(...)前16字节
内容   = 一串 QDataStream QByteArray，每个 BE32 长度 + 数据
密钥   = PBKDF2-HMAC-SHA1(密码="", 盐, 迭代=4, 输出=256字节)
加解密 = AES-256-IGE，密钥由 prepareAES_oldmtp(SHA1(明文)前16字节) 派生
```

对应的 C++ 出处：

| 本项目文件 | 复刻的源码 |
|---|---|
| `tdf_crypto.py` | `storage/details/storage_file_utilities.cpp`、`mtproto/mtproto_auth_key.cpp` |
| `langpack.py` | `lang/lang_instance.cpp` 的 `Instance::serialize()` |
| `escapes.py` | `lang/lang_file_parser.cpp`、`lang/lang_instance.cpp` 的 `ValueParser` |
| `deploy.py` | `storage/localstorage.cpp` 的 `writeSettings()` / `writeLangPack()` |
| `validate.py` | `lang_file_parser.cpp` 的 `readKeyValue()` |

语言包本体以 `#custom` 身份写入，同时把 `.strings` 原文内联进
`_customFileContent` —— 所以即使之后把 `.strings` 文件挪走或删掉，中文仍然生效。

### 复数与占位符

中文只有一种复数形态，`UpdatePluralRules` 对 `zh*` 走 `ChoosePlural1`（永远返回
`kShiftOther`），所以 `#one` 和 `#other` 填同一个中文串。

占位符（`{count}` `{user}` `{name}` …）必须和英文原文**完全一致**：多一个、少一个、
拼错一个，`ValueParser::readTag` 就会拒绝整个值，`ParseKeyValue` 随之跳过这个键，
界面退回英文。`fixes.py` 专门修官方中文包里有这类问题的键（例如
`lng_action_add_user` 把 `{user}` 写成了 `{users}`）。

---

## 文件

```
lang/zh_CN.strings            生成好的语言包（654 KB / 9993 键）
lang/exd_translations.json    exDesktop 私有键的中文（1178 条，补译改这里）
lang/en_lang.strings          exDesktop 英文原包，作为键表和兜底
lang/cloud_lang.strings       cloud_lng_* 云语言包键
cache/tdesktop_zh-hans.json   官方中文缓存，断网时回退用
relocalize.py                 一条命令：拉取 + 合并 + 校验 + 部署
deploy.py                     只负责写 tdata（语言包 + 代理）
validate.py                   按客户端真实规则校验 .strings
tdf_crypto.py                 TDF 容器 + PBKDF2 + AES-256-IGE
langpack.py                   Lang::Instance 序列化
escapes.py                    转义规范化
fixes.py                      占位符修复
```

## 备份与回滚

每次部署前自动把 `settingss` 备份到 `E:\chat\idm\exdesktop-backups\exdesktop-tdata-<时间戳>\`。
回滚就是把那份 `settingss` 拷回 `E:\exDesktop\tdata\`，并删掉 `tdata` 下多出来的
16 位十六进制命名的 `*s` 语言包文件。

## 数据来源

- 英文键表：exDesktop 仓库 `Telegram/Resources/langs/lang.strings`
- 官方中文：`translations.telegram.org` 的 `langpack.getLangPackFull` 接口
  （匿名可读，无需账号；该站证书链在本机不被信任，脚本里关掉了校验）
- exDesktop 私有键：本仓库 `lang/exd_translations.json`

## 许可

语言包文本源自 Telegram Desktop 官方翻译（GPLv2，随官方客户端发布）。
脚本为本项目原创，同样以 GPLv2 发布。exDesktop 与 Telegram Desktop 的版权归各自作者所有。
