# 电商商品采集原型

Windows 上使用 Node.js 24、npm 和 Chrome。当前适配器覆盖 FastMoss 中文商品详情页的已渲染快照。

## 独立程序

在本目录运行 `npm install`。在已登录 Chrome 中打开 `chrome://inspect/#remote-debugging`，启用远程调试，再打开需要采集的商品详情页。若 Chrome 弹出授权提示，请点允许。

在本目录运行 `node collect.mjs`。程序遍历已打开的商品页，逐页打印进度，并在当前目录写入 `products.sqlite`、`products.json` 和 Excel 可打开的 UTF-8 CSV（`products.csv`）。相同站点与商品 ID 更新同一行。JSON 和 CSV 是数据库中所有快照的导出。快照包含商品 ID、标题、页面地址、已渲染的小节标题、缩略图数量和采集时间。

## Chrome 插件

打开 `chrome://extensions`，打开开发者模式，点击“加载已解压的扩展程序”，选择本目录下的 `extension` 文件夹。打开中文商品详情页，从工具栏打开“电商商品采集”，点击“导出当前商品快照”。插件使用当前标签授权，独立生成 JSON 下载。

## 扩展适配器

在 `collect.mjs` 的适配器列表新增 URL 匹配与页面读取函数。现有 FastMoss 页面读取函数位于 `extension/fastmoss.mjs`，由桌面程序与插件共用。

真实浏览器检查和剩余验收见《测试报告》。
