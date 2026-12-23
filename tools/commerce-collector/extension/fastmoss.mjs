export function captureProduct() {
  const route = /^\/zh\/e-commerce\/detail\/(\d+)\/?$/.exec(location.pathname);
  const main = document.querySelector('main');
  const title = main?.querySelector('h1')?.innerText.trim();
  if (location.origin !== 'https://www.fastmoss.com' || !route || !title) {
    throw new Error('请打开已加载的 FastMoss 中文商品详情页');
  }
  return {
    adapter: 'fastmoss',
    productId: route[1],
    url: location.origin + location.pathname,
    capturedAt: new Date().toISOString(),
    title,
    sections: Array.from(main.querySelectorAll('h2'), heading => heading.innerText.trim()),
    thumbnailCount: main.querySelectorAll('img[alt^="Thumbnail "]').length
  };
}
