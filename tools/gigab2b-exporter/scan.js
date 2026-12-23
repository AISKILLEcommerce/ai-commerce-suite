globalThis.scanGigaProduct = async function () {
  const gallerySelectors = [
    '[class*="product-gallery" i]', '[class*="product-image" i]', '[class*="product-pic" i]',
    '[class*="goods-image" i]', '[class*="goods-pic" i]', '[class*="image-gallery" i]',
    '[class*="thumbnail" i]', '[class*="thumb-list" i]', '[class*="preview-list" i]',
    '.swiper', '.swiper-container', '.slick-slider', '.el-carousel'
  ].join(',');
  const detailSelectors = [
    '[itemprop="description"]', '#description', '#tab-description', '#product-info',
    '[class*="product-description" i]', '[class*="goods-description" i]',
    '[class*="description-content" i]', '[class*="detail-description" i]',
    '[class*="product-detail-content" i]', '[class*="detail-content" i]',
    '[class*="product-info-content" i]', '[class*="detail-images" i]'
  ].join(',');
  const text = value => (value || '').replace(/\s+/g, ' ').trim();
  const rect = node => node.getBoundingClientRect();
  const top = node => rect(node).top + scrollY;
  const shown = node => node.getClientRects().length && getComputedStyle(node).visibility !== 'hidden' &&
    !node.closest('[hidden], [aria-hidden="true"]');
  const chromeArea = 'header, footer, nav, aside, #commonHeader, #commonFooter';
  const startURL = location.href;
  const bodyText = document.body.innerText;
  const codePattern = /(?:^|[\s:：])(?:item\s*code|artikel\s*(?:nummer|code)|商品编码)\s*[:：]?\s*([\w][\w.-]{1,79})(?=\s|$)/i;
  const productData = [];
  const walk = value => {
    if (Array.isArray(value)) return value.forEach(walk);
    if (!value || typeof value !== 'object') return;
    if ([value['@type']].flat().some(type => /(?:^|\/)product$/i.test(type))) productData.push(value);
    if (value['@graph']) walk(value['@graph']);
    if (value.mainEntity) walk(value.mainEntity);
  };
  for (const json of document.querySelectorAll('script[type="application/ld+json"]')) {
    try { walk(JSON.parse(json.textContent)); } catch {}
  }

  const leaves = [...document.querySelectorAll('span, div, p, dt, th, td, label, strong, b, h1, h2, h3, h4, a, button, li, [role="tab"]')]
    .filter(node => !node.closest(chromeArea) && node.textContent.length < 200 && shown(node));
  const codeLabel = leaves.filter(node => /^(?:item\s*code|artikel\s*(?:nummer|code)|商品编码)\b/i.test(text(node.innerText)))
    .sort((a, b) => a.innerText.length - b.innerText.length)[0];
  let itemCode = '';
  for (let node = codeLabel, level = 0; node && level < 4; node = node.parentElement, level++) {
    const match = text(node.innerText).match(codePattern);
    if (match) { itemCode = match[1]; break; }
  }
  itemCode ||= bodyText.replace(/\u00a0/g, ' ').match(codePattern)?.[1] || '';
  const explicitSku = bodyText.match(/(?:^|\n)\s*(?:seller\s+)?SKU\s*[:：]\s*([\w][\w.-]{1,79})(?=\s|$)/i)?.[1] || '';
  const product = productData.find(entry => itemCode && [entry.sku, entry.mpn, entry.productID].map(String).includes(itemCode)) ||
    productData[0];
  const sku = explicitSku || itemCode || (product?.sku == null ? '' : String(product.sku));
  if (!sku && !product) throw new Error('请先登录并打开单个商品详情页。当前页面未识别到商品编号。');

  const stripBadge = value => text(value).replace(/\s*(?:On[- ]Site|Off[- ]Site)\s*$/i, '');
  const titleSelector = [
    'h1', 'h2', 'h3', '[role="heading"]', '[itemprop="name"]',
    '[class*="product-title" i]', '[class*="productTitle" i]', '[class*="goods-title" i]',
    '[class*="goodsTitle" i]', '[class*="product-name" i]', '[class*="productName" i]',
    '[class*="goods-name" i]', '[class*="detail-title" i]', '[class*="detailTitle" i]'
  ].join(',');
  const codeBox = codeLabel && rect(codeLabel);
  const validTitle = value => value.length >= 5 && value.length <= 650 &&
    !codePattern.test(value) && !/(?:…|\.\.\.)$/.test(value) &&
    !/^(?:GIGAB2B(?: marketplace)?|GigaCloud Technology|Product Info(?:rmation)?|Product Details|Specification|Downloads?|Home)$/i.test(value);
  const titleCandidates = [];
  const nodes = document.querySelectorAll(codeBox ?
    titleSelector + ', div, p, span, strong, b, [title]' : titleSelector);
  for (const node of nodes) {
    if (node.textContent.length > 680 ||
        node.closest(chromeArea + ', [aria-label*="breadcrumb" i], [class*="breadcrumb" i], [class*="bread-crumb" i]') ||
        !shown(node)) continue;
    const semantic = node.matches(titleSelector);
    const primary = node.matches('h1, [itemprop="name"], [aria-level="1"]');
    const box = rect(node);
    const nearCode = codeBox && Math.abs(box.left - codeBox.left) <= 125 &&
      box.top < codeBox.top - 4 && codeBox.top - box.top <= 245 && box.bottom <= codeBox.top + 20;
    if (codeBox ? !nearCode && !primary : !primary) continue;
    const value = stripBadge(node.innerText || node.getAttribute('title'));
    if (!validTitle(value)) continue;
    const style = getComputedStyle(node);
    const fontSize = Number.parseFloat(style.fontSize) || 0;
    const bold = (Number.parseInt(style.fontWeight, 10) >= 500 || /bold/i.test(style.fontWeight));
    if (!semantic && (!nearCode || value.length < 12 || fontSize < 14 && !bold)) continue;
    const positionScore = nearCode ?
      92 - Math.abs(box.bottom - codeBox.top) * 0.32 - Math.abs(box.left - codeBox.left) * 0.24 : 0;
    const score = positionScore + (primary ? 50 : semantic ? 22 : 0) +
      (bold ? 11 : 0) + Math.min(fontSize, 25) * 0.5 + Math.min(value.length, 160) * 0.18;
    titleCandidates.push({ node, value, score });
  }
  titleCandidates.sort((a, b) => b.score - a.score);
  const pickedTitle = titleCandidates[0];
  const titleNode = pickedTitle?.node;
  const metadataTitles = [
    product?.name,
    document.querySelector('meta[property="og:title"]')?.content,
    document.querySelector('meta[name="twitter:title"]')?.content,
    document.title.replace(/\s*[|–—-]\s*(?:GIGAB2B|GigaCloud Technology)\s*$/i, '')
  ];
  const title = pickedTitle?.value || metadataTitles
    .map(value => stripBadge(typeof value === 'string' ? value : '')).find(validTitle) || '';

  const currency = '(?:EUR|USD|GBP|CAD|AUD|CNY|RMB|CHF|PLN|SEK|BRL|US\\$|CA\\$|AU\\$|R\\$|[€$£¥])';
  const number = '\\d+(?:[.,\\u00a0 ]\\d+)*';
  const money = new RegExp('(?:' + currency + '\\s*' + number + '|' + number + '\\s*' + currency +
    ')(?:\\s*\\/\\s*(?:unit|piece|pc|st(?:ück)?\\b)|\\s+per\\s+(?:unit|piece))?', 'i');
  function findMoney(exact, prefix) {
    const labels = leaves.filter(node => exact.test(text(node.innerText)) || prefix.test(text(node.innerText)));
    labels.sort((a, b) => Number(exact.test(text(b.innerText))) - Number(exact.test(text(a.innerText))) ||
      Math.abs(top(a) - (codeLabel ? top(codeLabel) : 0)) - Math.abs(top(b) - (codeLabel ? top(codeLabel) : 0)));
    for (const label of labels) {
      for (let node = label, level = 0; node && level < 4; node = node.parentElement, level++) {
        const value = text(node.innerText);
        if (value.length > 200) break;
        if (!prefix.test(value)) continue;
        const suffix = value.replace(prefix, '');
        if (/estimated fulfillment fee/i.test(suffix) && exact.test('Price')) break;
        const match = suffix.match(money);
        if (match) return text(match[0]).replace(/\s*\/\s*/g, ' /');
      }
    }
    return '';
  }
  const price = findMoney(/^(?:Price|Unit Price|Preis|Stückpreis|单价)\s*[:：]?$/i,
    /^(?:Price|Unit Price|Preis|Stückpreis|单价)(?=\s|[:：€$£¥\d]|$)\s*[:：]?\s*/i);
  const dropshipFee = findMoney(/^(?:Estimated Fulfillment Fee|Drop\s*Shipping Fee|Versandgebühr|代发费(?:用)?)\s*[:：]?$/i,
    /^(?:Estimated Fulfillment Fee|Drop\s*Shipping Fee|Versandgebühr|代发费(?:用)?)\s*[:：]?\s*/i);

  function url(value) {
    if (typeof value !== 'string' || !value.trim()) return '';
    try {
      const resolved = new URL(value.trim(), document.baseURI);
      if (!['https:', 'http:'].includes(resolved.protocol) || resolved.username || resolved.password ||
          /(?:placeholder|transparent|loading|blank|spacer|sprite|favicon|logo)(?:[._/-]|$)/i.test(resolved.pathname) ||
          /\.(?:svg|ico|mp4|webm|pdf)$/i.test(resolved.pathname)) return '';
      resolved.hash = '';
      return resolved.href;
    } catch { return ''; }
  }
  function srcset(value) {
    return (value || '').split(/,\s+/).map(entry => {
      const [source, size] = entry.trim().split(/\s+/);
      return { source, size: parseFloat(size) || 1 };
    }).sort((a, b) => b.size - a.size).map(entry => entry.source);
  }
  function sources(node) {
    const original = ['data-original-image', 'data-original-src', 'data-original', 'data-large', 'data-large-src',
      'data-hires', 'data-big', 'data-big-image', 'data-full', 'data-full-src', 'data-zoom-image', 'data-zoom', 'data-image'];
    const anchor = node.closest('a[href]');
    const href = anchor?.getAttribute('href');
    const imageLink = /\.(?:png|jpe?g|webp|avif|gif|bmp)(?:[?#]|$)/i.test(href || '') ? href : '';
    const pictureSources = [...(node.closest('picture')?.querySelectorAll('source') || [])]
      .filter(source => !source.media || matchMedia(source.media).matches);
    const background = [...getComputedStyle(node).backgroundImage.matchAll(/url\(["']?([^"')]+)["']?\)/g)]
      .map(match => match[1]);
    return [...new Set([
      ...original.flatMap(name => [node.getAttribute(name), node.parentElement?.getAttribute(name)]),
      imageLink, ...srcset(node.getAttribute('data-srcset')), ...srcset(node.getAttribute('srcset')),
      ...pictureSources.flatMap(source => srcset(source.getAttribute('data-srcset') || source.srcset)),
      node.getAttribute('data-src'), node.getAttribute('data-lazy-src'), node.getAttribute('data-lazy'),
      node.currentSrc, node.getAttribute('src'), ...background
    ].map(url).filter(Boolean))];
  }
  const mediaSelector = 'img, [style*="background-image"], [data-original-image], [data-zoom-image]';
  const media = (root = document) => [...root.querySelectorAll(mediaSelector)].filter(node => !node.closest(chromeArea));
  const bounds = codeBox || (titleNode ? rect(titleNode) : null);
  const start = titleNode ? top(titleNode) : codeLabel ? top(codeLabel) : 0;
  const isHero = node => {
    const box = rect(node);
    const left = bounds && box.right <= bounds.left + 36;
    const above = bounds && box.bottom <= bounds.top + 40 && box.right > bounds.left;
    return shown(node) && box.width >= 180 && box.height >= 150 &&
      (left && Math.abs(top(node) - start) < 290 || above && top(node) >= 0 && start - top(node) < 800 ||
      !bounds && top(node) < 550);
  };
  const hero = media().filter(isHero).sort((a, b) =>
    rect(b).width * rect(b).height - rect(a).width * rect(a).height)[0];
  const main = [];
  const detail = [];
  const append = (list, choices) => {
    const primary = choices[0];
    if (primary && !list.some(entry => entry[0] === primary)) list.push(choices);
  };

  const info = leaves.filter(node => /^(?:Product Info(?:rmation)?|Product Details|Produktinformationen|Produktdetails|商品详情)$/i
    .test(text(node.innerText)) && top(node) >= start + 35).sort((a, b) => top(a) - top(b))[0];
  const markedSections = [...document.querySelectorAll(detailSelectors)].filter(node =>
    shown(node) && top(node) >= (info ? top(info) - 30 : start + 170));
  if (hero) {
    const box = rect(hero);
    const stripTop = top(hero) + box.height;
    const stripBottom = Math.min(info ? top(info) - 2 : Infinity, stripTop + 185);
    const strip = media().filter(node => {
      const thumb = rect(node);
      return node !== hero && thumb.width >= 24 && thumb.width <= 180 && thumb.height >= 24 && thumb.height <= 180 &&
        top(node) >= stripTop - 18 && top(node) < stripBottom &&
        thumb.left >= box.left - 12 && thumb.right <= box.right + 22 && shown(node);
    });
    const galleryRoots = [...new Set(strip.map(node => node.closest(gallerySelectors)).filter(Boolean))];
    const moreThumbs = galleryRoots.flatMap(root => media(root).filter(node => {
      const size = rect(node);
      return size.width >= 24 && size.width <= 180 && size.height >= 24 && size.height <= 180 &&
        top(node) >= stripTop - 23 && top(node) < stripBottom;
    }));
    const thumbs = [...new Set([...strip, ...moreThumbs])].sort((a, b) =>
      Math.abs(top(a) - top(b)) < 14 ? rect(a).left - rect(b).left : top(a) - top(b));
    // Read the large image for each thumbnail from the gallery's own displayed slide.
    const activeSlide = () => {
      const candidates = media().filter(node => {
        const area = rect(node);
        return isHero(node) && Math.abs(area.left - box.left) < 24 &&
          Math.abs(area.top - box.top) < 24 && getComputedStyle(node).opacity !== '0';
      });
      const node = candidates.find(candidate => candidate.closest('.swiper-slide-active,.slick-current,.is-active')) ||
        candidates[0];
      if (!node) return { key: '', choices: [] };
      const key = [node.getAttribute('src'), node.getAttribute('srcset'), node.getAttribute('data-src'),
        node.getAttribute('data-original-image'), getComputedStyle(node).backgroundImage].join('\n');
      return { key: key.trim() || node.currentSrc || sources(node)[0] || '', choices: sources(node) };
    };
    const selectedThumb = thumb => {
      for (let node = thumb, depth = 0; node && depth < 3; depth++, node = node.parentElement) {
        if (rect(node).width > 200) break;
        if (node.matches('[aria-current="true"], [aria-selected="true"], [data-active="true"], .active, .selected, .is-active, .is-selected, .swiper-slide-thumb-active, .slick-current')) return true;
      }
      return false;
    };
    function selectThumb(thumb, before) {
      if (!thumb.isConnected || location.href !== startURL) return false;
      const link = thumb.closest('a[href]');
      const href = text(link?.getAttribute('href'));
      if (href && !/^(?:#|javascript:\s*void\(\s*0\s*\)\s*;?)$/i.test(href)) return false;
      const button = thumb.closest('button');
      if (button?.form && button.type !== 'button') return false;
      const hover = { bubbles: true, composed: true, view: window };
      thumb.dispatchEvent(new MouseEvent('mouseover', hover));
      if (activeSlide().key === before.key) thumb.click();
      return true;
    }
    function readSlideAfter(thumb, before) {
      return new Promise(resolve => {
        let settle;
        let timeout;
        const finish = result => {
          observer.disconnect();
          clearTimeout(settle);
          clearTimeout(timeout);
          resolve(result);
        };
        const sample = () => {
          const current = activeSlide();
          if (!current.key || current.key === before.key) return;
          clearTimeout(settle);
          settle = setTimeout(() => finish(activeSlide()), 65);
        };
        const observer = new MutationObserver(sample);
        observer.observe(document.body, { subtree: true, childList: true, attributes: true,
          attributeFilter: ['src', 'srcset', 'data-src', 'data-original-image', 'style', 'class', 'aria-hidden'] });
        timeout = setTimeout(() => {
          const current = activeSlide();
          finish(current.key !== before.key ? current : null);
        }, 900);
        if (selectThumb(thumb, before)) sample();
        else finish(null);
      });
    }
    const initial = activeSlide();
    const originalThumb = thumbs.find(selectedThumb) ||
      thumbs.find(thumb => sources(thumb).some(link => initial.choices.includes(link)));
    const scannedThumbs = new Set();
    const coveredOriginal = new Set();
    let currentThumb = originalThumb;
    try {
      for (const thumb of thumbs) {
        const thumbnailChoices = sources(thumb);
        if (location.href !== startURL) break;
        if (scannedThumbs.has(thumbnailChoices[0])) continue;
        if (thumbnailChoices[0]) scannedThumbs.add(thumbnailChoices[0]);
        const before = activeSlide();
        const slide = thumb === currentThumb ? before : await readSlideAfter(thumb, before);
        if (slide) {
          currentThumb = thumb;
          if (slide.key === initial.key) initial.choices.forEach(link => coveredOriginal.add(link));
        }
        const full = slide && (slide.key === before.key || slide.key === initial.key ?
          slide.choices : slide.choices.filter(link => !before.choices.includes(link)));
        append(main, [...new Set([...(full || []), ...thumbnailChoices])]);
      }
    } finally {
      if (originalThumb && currentThumb !== originalThumb) {
        await readSlideAfter(originalThumb, activeSlide());
      }
    }
    if (!initial.choices.some(link => coveredOriginal.has(link))) append(main, initial.choices.length ? initial.choices : sources(hero));
    const slider = hero.closest('.swiper, .swiper-container, .slick-slider, .el-carousel, [class*="gallery" i]');
    if (slider) for (const node of media(slider)) {
      const box = rect(node);
      if ((box.width >= 180 && box.height >= 150) || node.matches('[data-zoom-image], [data-original-image]')) {
        append(main, sources(node));
      }
    }
  }
  for (const image of (Array.isArray(product?.image) ? product.image : [product?.image])) {
    const link = url(typeof image === 'object' && image ? image.contentUrl || image.url : image);
    if (link) append(main, [link]);
  }
  if (!main.length) {
    const link = url(document.querySelector('meta[property="og:image"]')?.content);
    if (link && product) append(main, [link]);
  }

  const footer = document.querySelector('footer, #commonFooter');
  const stopHeading = leaves.filter(node => /^(?:Related Products|Recommended for You|You May Also Like|Similar Products|Ähnliche Produkte)$/i
    .test(text(node.innerText)) && top(node) > (info ? top(info) + 50 : start + 300))
    .sort((a, b) => top(a) - top(b))[0];
  const leftBoundary = hero ? rect(hero).left : 0;
  const rightBoundary = info ? Math.max(rect(info).right + 120, titleNode ? rect(titleNode).right : innerWidth) : innerWidth;
  const detailEnd = Math.min(footer && shown(footer) ? top(footer) : Infinity,
    stopHeading ? top(stopHeading) : Infinity);
  const isDetail = node => {
    if (!shown(node)) return false;
    const box = rect(node);
    if (box.width && box.width < 48 || box.height && box.height < 32) return false;
    if (markedSections.some(section => section.contains(node))) return true;
    return !!info && top(node) > top(info) + 14 && top(node) < detailEnd &&
      box.left >= leftBoundary - 25 && box.left < rightBoundary && box.width >= 100;
  };
  const captureDetails = () => {
    for (const node of media().filter(isDetail)) append(detail, sources(node));
  };
  captureDetails();

  // Move through the existing Product Info area to activate scroll-based image lazy loading.
  if (info || markedSections.length) {
    const originalScroll = { x: scrollX, y: scrollY };
    const first = Math.max(0, (info ? top(info) : top(markedSections[0])) - 70);
    const step = Math.max(350, Math.floor(innerHeight * 0.85));
    try {
      for (let offset = 0; offset < 28; offset++) {
        if (location.href !== startURL) throw new Error('扫描期间切换了商品，请重新扫描。');
        const position = first + offset * step;
        if (position > Math.min(detailEnd, document.documentElement.scrollHeight) + step) break;
        scrollTo({ top: position, behavior: 'instant' });
        await new Promise(resolve => setTimeout(resolve, offset ? 110 : 250));
        captureDetails();
        if (scrollY + innerHeight >= Math.min(detailEnd, document.documentElement.scrollHeight) - 2) break;
      }
    } finally {
      if (location.href === startURL) scrollTo({ left: originalScroll.x, top: originalScroll.y, behavior: 'instant' });
    }
  }
  const currentCode = document.body.innerText.replace(/\u00a0/g, ' ').match(codePattern)?.[1];
  if (location.href !== startURL || (itemCode && currentCode && itemCode !== currentCode)) {
    throw new Error('扫描期间商品发生变化，请重新扫描。');
  }
  return { title, sku, itemCode, price, dropshipFee, source: startURL, main, detail };
};
