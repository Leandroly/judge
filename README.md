# Senior Design Judging Sheet

面向评委的网页使用英文。所有评委打开同一个首页，用各自的评分码登录。组织者从 `/admin` 创建评委、查看排名，并下载 CSV。

## 本地安装（Windows PowerShell）

在项目目录运行以下命令。项目使用 Python 3.10 或更新版本。

```powershell
cd C:\Users\henry\Projects\Judging
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

## 本地启动

首次启动时设置组织者密码，至少 12 个字符。以后更换密码也使用同一条命令。

```powershell
.\.venv\Scripts\python.exe -m flask --app app set-admin
```

启动本地网站。

```powershell
.\.venv\Scripts\python.exe -m flask --app app run
```

评委入口是 [本地评分页](http://127.0.0.1:5000/)，组织者入口是 [本地后台](http://127.0.0.1:5000/admin)。若要在同一台电脑上同时体验两种身份，可以用普通窗口打开后台，再用无痕窗口打开评委入口。

## PythonAnywhere 部署

1. 在 PythonAnywhere 的 **Files** 页面，把 `Judging.zip` 上传到自己的 home 目录。压缩包内已有 `Judging/` 顶层目录。
2. 打开 **Consoles → Bash**，在账户可用的 Python 版本中选择 3.10 或更新版本。以下以 3.13 为例。

   ```bash
   cd ~
   unzip Judging.zip
   cd ~/Judging
   mkvirtualenv --python=/usr/bin/python3.13 senior-judging
   python -m pip install -r requirements.txt
   python -m flask --app app set-admin
   ```

3. 在 **Web → Add a new web app** 选择 **Manual configuration**，选与虚拟环境相同的 Python 版本。将 **Virtualenv** 指向 `/home/YOUR_USERNAME/.virtualenvs/senior-judging`，把 `YOUR_USERNAME` 换成自己的账户名。
4. 点击 **WSGI configuration file**，用以下内容替换该 Web app 的示例配置。

   ```python
   import sys

   project_dir = "/home/YOUR_USERNAME/Judging"
   if project_dir not in sys.path:
       sys.path.insert(0, project_dir)

   from wsgi import application
   ```

5. 本项目使用 SQLite。为这场评审将 Web app 配置为 **1 个 web worker**，让评分请求依次完成短写入。可以同时有多位评委填写各自的页面。PythonAnywhere 的网络文件系统在多 worker 并发写 SQLite 时存在已知问题。[数据库说明](https://help.pythonanywhere.com/pages/MySiteIsSlow/#sqlite)
6. 在 **Web** 页面启用 **Force HTTPS**（如果该选项可用），点击 **Reload**。用面板显示的实际 HTTPS 域名访问首页和 `/admin`。项目只通过 Flask 的 `static/` 提供样式与脚本，无需额外配置静态目录映射。部署步骤可参照 [PythonAnywhere 的 Flask 指南](https://help.pythonanywhere.com/pages/Flask/)。

## 现场使用

1. 在 `/admin` 登录。为每位评委输入姓名，点 **Create judge code**。在 **Judging panel** 的姓名下方可随时查看并复制 **Login code**，把它和同一个首页网址发给对应评委。旧版本只存了验证码的哈希，升级时会为已有评委生成一个可在后台查看的登录码；之前发出的旧码也能进入同一账户，沿用已有评分。
2. 首次登录默认打开 **NestWatch**。在 **Presentation order** 中可以随时选择任意一组。六项各选一个 0–5 的整数，点 **Save and continue** 保存。系统按演示顺序打开下一支未评队伍，到列表末尾会从头查找。换设备用同一码登录会从最靠前的未评队伍继续。
3. 回到已评队伍，点 **Save changes** 可更新原来的评分。切组前请先保存需要保留的修改。全部 18 组评完后会显示个人完成清单，仍可重新打开任一组改分。
4. 后台点 **Refresh results** 查看最新排名，点击评委姓名查看该评委的逐项分数。**Download rankings CSV** 导出组排名、已评人数和平均分；**Download scorecards CSV** 导出评委、组号、队名、六项原始分、加权总分和 UTC 保存时间。
5. 如需作废某位评委原有的登录码，打开该评委后台详情查看 Judge ID，例如 3。在已激活的项目环境中运行以下命令，后台会显示新码，已有评分会保留。

   ```bash
   python -m flask --app app replace-code 3
   ```

6. 测试结束后，在 `/admin` 的 **Judging panel** 下方点 **Reset all scores → Confirm reset**，即可清空所有评委的评分。评委姓名、个人码和管理员密码会保留。只有点击确认才会清空，操作无法在后台撤销。
7. 如需重新组建评审团，点 **Remove all judges → Confirm removal of all judges**。确认后会删除所有评委及其评分，旧登录码和已登录会话失效。管理员仍能登录，队伍名单和评分标准可继续使用。
8. 如需移除单个评委，在 **Judging panel** 找到该评委，点姓名下方的 **Remove judge**，核对姓名和编号后点 **Confirm removal**。该评委的登录码和已登录会话随即失效，排名会用其余评委的分数重新计算。

## 每组资料与评委说明

每组评分页在队名和成员名单下方显示 **Project materials** 和 **Notes for judges from TAs**。在 `data/presentation_order.csv` 中按组号找到对应行，维护这两列：

- `drive_url`：18 组的 Google Drive 文件夹链接均已填写，页面显示 **Open Google Drive**，点击在新标签页打开资料。后续可替换为新的完整 HTTPS 链接；如果留空，页面显示 **Google Drive link coming soon**。
- `judge_notes`：18 组均已填入给评委的英文项目介绍和 deliverables，可分别更新。支持分段换行。

例如，NestWatch 对应的一行可以改为以下形式；链接中的 `YOUR_FOLDER_ID` 换成实际文件夹 ID：

```csv
12,NestWatch,https://drive.google.com/drive/folders/YOUR_FOLDER_ID,"A short project synopsis. Deliverables: prototype, test results, and final report."
```

CSV 内容含逗号或换行时，用双引号包住整个单元格；内容中的双引号写成两个双引号。保持原有组号、队名和行顺序。保存后重启本地 Flask 服务，或在 PythonAnywhere 点击 **Reload**，即可加载更新。

## 分数与排名

每项选择 0–5 分，旁边的 **Weight** 表示该项权重。例如 Technical approach 的权重为 4，选择 3 分就计入 12 分。Value proposition 评的是 proof of concept 是否展示了对目标用户的价值。

```text
单张总分 = 1 × Problem statement + 4 × Technical approach
         + 3 × Test and validation + 1 × Value proposition
         + 2 × Deliverable + 3 × Appendix
组平均分 = 该组已提交评分表的总分之和 ÷ 该组已提交评分表数
```

每张满分 70。未评分的组暂时没有名次，明确提交的 0 分计入平均。系统按精确平均值从高到低排名，相同平均值并列，例如 1、1、3。页面保留两位小数。所有已注册评委均完成所有组时，后台显示 **Final ranking**；此前显示 **Provisional ranking** 和各组已评分人数。后续如有改分，排名随之更新。

## 数据与验证

- `data/groups.csv` 是提供的成员名单，来源为 `attendance 915 - Sheet1.csv`。系统按组号关联成员。
- `data/presentation_order.csv` 保存队名、演示顺序、Google Drive 链接和给评委的项目说明，从第 1 行数据往下依次展示。场次和预计开始时间未纳入网页。
- 运行数据保存在 `instance/judging.sqlite3`，含评委身份、分数和后台设置。重新发布代码时保留该文件。发布包仅包含项目源码与赛事名单。
- 在 PythonAnywhere 的 Bash 中，后续进入项目环境可执行 `workon senior-judging` 和 `cd ~/Judging`。

快速自测使用独立临时数据库。测试覆盖完整的双评委评分、并列与零分、自由切组改分、并发与重复保存、换设备续评、重置和 CSV 导出。

```powershell
.\.venv\Scripts\python.exe -m unittest -v
```
