// Attendance: the selfie + GPS clock card, and the branch tablet's rotating QR.
(function () {
  const csrf = () => JSON.parse(document.body.getAttribute('hx-headers') || '{}')['X-CSRF-Token'];
  const text = () => { try { return JSON.parse(document.getElementById('att-text').textContent); } catch (e) { return {}; } };

  function position() {
    return new Promise((resolve, reject) => {
      if (!navigator.geolocation) { reject(new Error('nogps')); return; }
      navigator.geolocation.getCurrentPosition(resolve, reject, { enableHighAccuracy: true, timeout: 20000, maximumAge: 0 });
    });
  }

  // Clock in/out with a selfie and the phone's location. The server checks the distance and stores the photo.
  window.clockCard = function () {
    const el = document.getElementById('att-data');
    const data = el ? JSON.parse(el.textContent) : {};
    return {
      t: text(), kind: data.next_kind, branch: data.branch || '', photo: '', where: null, step: 'idle', error: '',
      busy: false,
      async pick(ev) {
        const f = ev.target.files && ev.target.files[0];
        if (!f) return;
        this.error = '';
        try { this.photo = await window.shrinkImage(f, { side: 480, max: 150000 }); } catch (e) { this.error = this.t.photo_fail; return; }
        this.locate();
      },
      async locate() {
        this.step = 'locating'; this.where = null;
        try {
          const p = await position();
          this.where = { lat: p.coords.latitude, lng: p.coords.longitude, accuracy: Math.round(p.coords.accuracy) };
          this.step = 'ready';
        } catch (e) {
          this.step = 'idle';
          this.error = e && e.code === 1 ? this.t.gps_denied : this.t.gps_fail;
        }
      },
      async send() {
        if (this.busy || !this.photo || !this.where) return;
        this.busy = true; this.error = '';
        try {
          const r = await fetch('/attendance/clock', {
            method: 'POST', headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': csrf() },
            body: JSON.stringify({ method: 'selfie', kind: this.kind, branch_id: this.branch, photo: this.photo, ...this.where }),
          });
          const res = await r.json().catch(() => ({}));
          if (r.ok && res.ok) {
            window.toast(res.message);
            setTimeout(() => window.location.reload(), 600);
          } else {
            this.error = Object.values(res.errors || {}).join(' ') || ('Error ' + r.status);
          }
        } catch (e) {
          this.error = this.t.offline;
        } finally {
          this.busy = false;
        }
      },
      reset() { this.photo = ''; this.where = null; this.step = 'idle'; this.error = ''; },
    };
  };

  // Branch tablet: a new QR every 30 seconds (the server signs it; this page only draws it).
  window.qrTablet = function () {
    const el = document.getElementById('att-data');
    const data = el ? JSON.parse(el.textContent) : {};
    return {
      token: '', left: 30, error: false, url: '',
      init() { this.load(); setInterval(() => this.tick(), 1000); },
      tick() { this.left = Math.max(0, this.left - 1); if (this.left === 0) this.load(); },
      async load() {
        try {
          const r = await fetch('/attendance/qr/token?branch=' + encodeURIComponent(data.branch), { cache: 'no-store' });
          if (!r.ok) throw new Error(r.status);
          const res = await r.json();
          this.error = false; this.left = res.seconds; this.url = res.url;
          if (res.token !== this.token) { this.token = res.token; this.draw(res.url); }
        } catch (e) {
          this.error = true; this.left = 5;
        }
      },
      draw(url) {
        const q = window.qrcode(0, 'M');
        q.addData(url); q.make();
        this.$refs.qr.innerHTML = q.createSvgTag({ cellSize: 8, margin: 2, scalable: true });
      },
    };
  };
})();
