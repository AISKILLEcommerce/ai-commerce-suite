# SSEU 首页参考资源

本次按用户指定的 haomao.pro 首页实现复现。参考入口为 https://haomao.pro/ ，公开静态场景来源为 https://qr.haomaotoken.com/Doma/index.html 。取得资源用于此次项目首页，来源记录与本地文件哈希在 `app/static/sseu-scene/SOURCES.json`。

本地复制的场景资源包括山体 glb、光照/噪声/材质纹理、渲染 bundle、GSAP 与 ScrollTrigger bundle，以及参考首屏/展示区样式。改动包括本地资源路径、去除外部字体加载、替换 Astro 路由和新闻历史模块、添加本站的暂停/回退控制。

渲染 bundle 内保留了 Three.js Authors 的 MIT 标识、fflate 来源及许可链接；GSAP/ScrollTrigger 的原版权与 standard-license 链接也保持在源码注释中。相关标识分别适用于各自的库，不将参考页面模型、贴图或全部样式笼统标为 MIT。

没有分发参考站的 Century Gothic 字体文件、Logo 图片、公司资质、备案资料、下载软件或第三方账户内容。S 图形标记为本项目 SVG；功能预览图为本项目隔离 Mock 数据生成的截图。
