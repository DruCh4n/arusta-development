// Shrink a picked photo in the browser before upload: longest side <= 640 px and <= 300 KB.
// preferPng keeps sharp edges (good for QR codes) when the PNG is small enough.
window.shrinkImage = async function (file, opts) {
  const o = Object.assign({ side: 640, max: 300 * 1024, preferPng: false }, opts || {});
  const img = await new Promise((ok, bad) => { const i = new Image(); i.onload = () => ok(i); i.onerror = bad; i.src = URL.createObjectURL(file); });
  const scale = Math.min(1, o.side / Math.max(img.width, img.height));
  const c = document.createElement('canvas');
  c.width = Math.round(img.width * scale); c.height = Math.round(img.height * scale);
  const g = c.getContext('2d');
  g.fillStyle = '#fff'; g.fillRect(0, 0, c.width, c.height);
  if (o.preferPng) g.imageSmoothingEnabled = false;
  g.drawImage(img, 0, 0, c.width, c.height);
  URL.revokeObjectURL(img.src);
  const size = (u) => Math.round(u.length * 0.75);
  if (o.preferPng) { const png = c.toDataURL('image/png'); if (size(png) <= o.max) return png; }
  let q = 0.85, url = c.toDataURL('image/jpeg', q);
  while (size(url) > o.max && q > 0.3) { q -= 0.1; url = c.toDataURL('image/jpeg', q); }
  if (size(url) > o.max) throw new Error('too big');
  return url;
};
