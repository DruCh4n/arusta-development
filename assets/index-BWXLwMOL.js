(function(){const a=document.createElement("link").relList;if(a&&a.supports&&a.supports("modulepreload"))return;for(const t of document.querySelectorAll('link[rel="modulepreload"]'))r(t);new MutationObserver(t=>{for(const i of t)if(i.type==="childList")for(const l of i.addedNodes)l.tagName==="LINK"&&l.rel==="modulepreload"&&r(l)}).observe(document,{childList:!0,subtree:!0});function o(t){const i={};return t.integrity&&(i.integrity=t.integrity),t.referrerPolicy&&(i.referrerPolicy=t.referrerPolicy),t.crossOrigin==="use-credentials"?i.credentials="include":t.crossOrigin==="anonymous"?i.credentials="omit":i.credentials="same-origin",i}function r(t){if(t.ep)return;t.ep=!0;const i=o(t);fetch(t.href,i)}})();const h="6282114412187",n="Arusta Development",v={logo:'<path d="M4 20 12 4l8 16"/><path d="M7.5 13h9"/>',arrow:'<path d="M5 12h14M13 6l6 6-6 6"/>',check:'<path d="M20 6 9 17l-5-5"/>',clock:'<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',cal:'<rect x="3" y="4" width="18" height="18" rx="2"/><path d="M16 2v4M8 2v4M3 10h18"/>',face:'<path d="M3 7V5a2 2 0 0 1 2-2h2M17 3h2a2 2 0 0 1 2 2v2M21 17v2a2 2 0 0 1-2 2h-2M7 21H5a2 2 0 0 1-2-2v-2"/><circle cx="9" cy="10" r=".5"/><circle cx="15" cy="10" r=".5"/><path d="M9 15a4 4 0 0 0 6 0"/>',pin:'<path d="M12 22s7-6.5 7-12a7 7 0 0 0-14 0c0 5.5 7 12 7 12z"/><circle cx="12" cy="10" r="2.5"/>',leave:'<path d="M17 8a5 5 0 0 0-10 0c0 7-3 9-3 9h16s-3-2-3-9"/><path d="M10 21h4"/>',receipt:'<path d="M5 2v20l3-2 2 2 2-2 2 2 2-2 3 2V2l-3 2-2-2-2 2-2-2-2 2z"/><path d="M9 8h6M9 12h6"/>',swap:'<path d="M7 4 3 8l4 4M3 8h14M17 20l4-4-4-4M21 16H7"/>',users:'<path d="M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2"/><circle cx="9" cy="7" r="4"/><path d="M22 21v-2a4 4 0 0 0-3-3.9M16 3.1a4 4 0 0 1 0 7.8"/>',doc:'<path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><path d="M14 2v6h6M9 13h6M9 17h4"/>',chart:'<path d="M3 3v18h18"/><path d="M8 17V9M13 17V5M18 17v-6"/>',shield:'<path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z"/><path d="m9 12 2 2 4-4"/>',phone:'<rect x="7" y="2" width="10" height="20" rx="2"/><path d="M11 18h2"/>',qr:'<rect x="3" y="3" width="7" height="7" rx="1"/><rect x="14" y="3" width="7" height="7" rx="1"/><rect x="3" y="14" width="7" height="7" rx="1"/><path d="M14 14h3v3M21 14v.01M17 21h4v-4"/>',box:'<path d="M21 8 12 3 3 8v8l9 5 9-5z"/><path d="m3 8 9 5 9-5M12 13v8"/>',info:'<circle cx="12" cy="12" r="9"/><path d="M12 11v5M12 8h.01"/>',plus:'<path d="M12 5v14M5 12h14"/>',wa:'<path d="M3 21l1.7-5A8.5 8.5 0 1 1 8 19.3z"/><path d="M9 9.5c0 3 2.5 5.5 5.5 5.5l1.2-1.4-2-1-1 .8a4 4 0 0 1-2.1-2.1l.8-1-1-2z"/>'},e=(s,a="")=>`<svg class="ic ${a}" viewBox="0 0 24 24" aria-hidden="true">${v[s]}</svg>`,u=s=>`https://wa.me/${h}?text=${encodeURIComponent(s)}`,c=u(`Hi ${n}, I'd like a demo of the workforce system.`),d=`
<div class="phone"><div class="screen">
  <div class="p-top"><span>Clock in</span><span class="chip ok">${e("pin")}Store · 42 m</span></div>
  <div class="p-shift"><small>Today's shift</small><b>07:00 – 15:00</b><span>Break 11:00 · auto</span></div>
  <div class="selfie"><div class="ring"></div><div class="head"></div><span class="turn">Turn your head left ←</span></div>
  <ul class="checks">
    <li>${e("check")}Face match</li><li>${e("check")}Liveness</li><li>${e("check")}Anti-spoof</li><li>${e("check")}Inside radius</li>
  </ul>
  <button class="p-btn">Clock in · 06:52</button>
</div></div>`,f=`
<div class="board">
  <div class="b-head"><b>Today on the floor</b><span class="muted">Wed · 07:14 WIB</span></div>
  <div class="b-kpis"><div><b>38</b><span>In</span></div><div class="warn"><b>4</b><span>Late</span></div><div class="bad"><b>2</b><span>Not in yet</span></div><div><b>6</b><span>On leave</span></div></div>
  <table>
    <tr><td><i class="av a1"></i>Rina P.</td><td>07:00</td><td><span class="st ok">Present</span></td></tr>
    <tr><td><i class="av a2"></i>Dimas A.</td><td>07:00</td><td><span class="st warn">Late · paid from 08:00</span></td></tr>
    <tr><td><i class="av a3"></i>Sari W.</td><td>08:00</td><td><span class="st muted">Scheduled</span></td></tr>
    <tr><td><i class="av a4"></i>Bayu K.</td><td>06:00</td><td><span class="st bad">Not in yet</span></td></tr>
  </table>
</div>`,m=(()=>{const s=["Mon","Tue","Wed","Thu","Fri","Sat","Sun"],a=[["Rina","FT",["A","A","off","B","B","A","off"]],["Dimas","PT",["off","C","C","off","C","B","B"]],["Sari","JB",["B","off","A","A","off","C","C"]],["Bayu","CPT",["A","B","B","A","A","off","off"]]],o={A:"06–14",B:"14–23",C:"10–15",off:"Off"};return`<div class="sched">
    <div class="s-head"><b>Work Schedule · Week 51</b><span class="lock">🔒 Locked</span></div>
    <div class="s-grid"><span></span>${s.map(r=>`<span class="dh">${r}</span>`).join("")}
    ${a.map(([r,t,i])=>`<span class="nm">${r}<small>${t}</small></span>${i.map(l=>`<span class="cell s${l}">${o[l]}</span>`).join("")}`).join("")}
    </div></div>`})(),b=`
<div class="flow">
  <div class="req"><span class="muted">Annual leave · HO</span><b>23 – 27 Dec · 3 days</b></div>
  <ol>
    <li class="done">${e("check")}<div><b>Submitted</b><span>Balance 9 → 6 after approval</span></div></li>
    <li class="done">${e("check")}<div><b>Direct boss approved</b><span>From the department leader</span></div></li>
    <li class="now"><i></i><div><b>Waiting for People team</b><span>Final approval</span></div></li>
  </ol>
  <div class="hist">History is kept: who did what, and when.</div>
</div>`,y=(()=>{const s=[62,71,58,80,77,92,88],a=100;return`<div class="iplh">
    <div class="b-head"><b>IPLH · items per labour hour</b><span class="muted">7 days</span></div>
    <div class="bars">${s.map((o,r)=>`<div class="col"><span style="height:${o/a*100}%"></span><small>${["M","T","W","T","F","S","S"][r]}</small></div>`).join("")}</div>
    <div class="iplh-foot"><div><small>Labour cost</small><b>14.2%</b></div><div><small>Paid hours</small><b>1,284</b></div><div><small>Recommended</small><b>1,190</b></div></div>
  </div>`})(),g=[["clock","Shift & attendance","Shift templates, opening hours, weekly schedules with lock, and one paid-hours engine shared by every report.",["Work Schedule","Statuses","Paid hours"]],["face","Anti-cheat clock-in","Each person scans a store code with their own phone, takes a selfie and shares GPS. Face match, head-turn liveness and spoof detection.",["Face match","Liveness","GPS radius"]],["swap","Swaps, covers & moves","Staff swap or hand over shifts from the phone (H-1 rule), AMs lend staff to other stores, and coverage shows the gaps.",["Change Shift","Manpower moves","Coverage"]],["leave","Leave & public holidays","Leave types, live balances and PH days that expire after 30 days. One-step for stores, two-step boss → People team for head office.",["Balances","PH days","Holiday calendar"]],["receipt","Claims","Multi-receipt claims with photos. Approve some lines, approve less, or send back to the store with a note.",["CLM numbers","Partial approval","Store review"]],["users","Hire to retire","Public apply form, onboarding, contracts with e-sign, probation, promotions, warning letters, assets and offboarding.",["Recruitment","Contracts","Offboarding"]],["chart","Reports that agree","Attendance, labour cost & IPLH, payroll summary and recommended vs scheduled hours, all from the same numbers.",["IPLH","Payroll","Excel export"]],["shield","Roles & scope","Admin, People team, Ops Head, Area Managers and stores. AMs only ever see their own stores, in every list and export.",["Role Access","AM scope","Audit trail"]]],k=[["Breaks set themselves","FT and Captain: no break up to 5 h. PT, JB and interns: none up to 4 h. Longer: one unpaid hour, placed at the quietest time."],["Late is paid from the next hour","Clock in at 08:15 for an 08:00 shift and pay starts at 09:00. The screen shows both times."],["Nothing is overwritten","Corrections keep the original punch, promotions keep the old position, replaced contracts stay as Superseded."],["Warning letters number themselves","No letter in force: SP1. SP1 in force: SP2. Each counts for 6 months, then the count restarts."],["Swaps only from tomorrow","Change requests go AM → colleague → done, and both schedules update on their own."],["One person per 8 items","The recommended roster sizes each hour on the store's own sales, inside the labour-cost limit."]],w=[["Admin","Everything, including setup and role access."],["People team","All people pages, final approvals and records."],["Ops Head","People and schedules across every store."],["Area Manager","Only their stores: approvals, schedules, moves."],["Store device","The counter clock screen and today's roster."],["Staff app","Clock in, shifts, leave, claims, my data."]],$=["Clock in with selfie & GPS","This week's shifts","Swap or cover a shift","Attendance & corrections","Leave & balances","Multi-receipt claims","My data & documents","Approvals for bosses"],M=[["Who is it built for?","Businesses with shift teams across many locations, such as coffee chains, restaurants and retail, plus a head office that works without shifts."],["Do my staff need to install an app?","No app store needed. It opens in the phone browser and can be added to the home screen like an app."],["How do you stop buddy punching?","Each person clocks in with their own phone: a one-time store code, GPS inside the store radius, and a selfie checked against their profile photo, with head-turn and spoof detection."],["Can it follow our own rules?","Yes. Breaks, grace minutes, leave types, claim limits, approval steps and page access are all settings."],["Where is the data kept?","In its own database, separate from any other system. Photos and documents are private and only shown to people allowed to see them."]],p=["Work Schedule","Selfie clock-in","GPS radius","Recommended roster","Change Shift","Leave","PH days","Claims","Approvals","Recruitment","Onboarding","Contracts & e-sign","Probation","Warning letters","Assets","Offboarding","IPLH","Payroll summary"].map(s=>`<span>${s}</span><i>✦</i>`).join("");document.getElementById("app").innerHTML=`
<nav class="nav">
  <a class="brand" href="#top" aria-label="${n}"><span class="logo">${e("logo")}</span><span class="brand-t">${n}</span></a>
  <div class="links"><a href="#features">Features</a><a href="#clock">Clock-in</a><a href="#rules">Rules</a><a href="#roles">Roles</a><a href="#faq">FAQ</a></div>
  <a class="signin" href="./app/">Sign in</a>
  <a class="btn primary" href="${c}" target="_blank" rel="noopener">Request a demo${e("arrow")}</a>
</nav>

<header class="hero" id="top">
  <div class="glow" aria-hidden="true"></div>
  <div class="hero-copy">
    <span class="eyebrow"><i></i>Workforce system for shift teams</span>
    <h1>Every shift, every clock-in,<br><span class="grad">every rupiah.</span></h1>
    <p>Schedules, anti-cheat clock-in, leave, claims, approvals and payroll-ready reports, in one system for your stores and your head office.</p>
    <div class="cta-row">
      <a class="btn primary lg" href="${c}" target="_blank" rel="noopener">Request a demo${e("arrow")}</a>
      <a class="btn lg ghost" href="#features">See the features</a>
    </div>
    <ul class="stats"><li><b>8</b>modules</li><li><b>6</b>roles</li><li><b>1</b>paid-hours engine</li></ul>
  </div>
  <div class="hero-visual">
    <div class="window"><div class="bar"><i></i><i></i><i></i><span>Home · Today</span></div>${f}</div>
    ${d}
  </div>
</header>

<div class="strip" aria-hidden="true"><div class="strip-track">${p}${p}</div></div>

<section class="sec" id="features">
  <p class="kicker">Features</p>
  <h2>Everything HR, ops and area managers do, in one place</h2>
  <div class="grid4">${g.map(([s,a,o,r],t)=>`
    <article class="card mod"><span class="mod-ic c${t}">${e(s)}</span><h3>${a}</h3><p>${o}</p>
    <div class="tags">${r.map(i=>`<span>${i}</span>`).join("")}</div></article>`).join("")}
  </div>
</section>

<section class="sec alt split" id="schedule">
  <div class="copy">
    <p class="kicker">Shift & attendance</p>
    <h2>Plan the week. Lock it. Judge attendance against it.</h2>
    <ul class="ticks">
      <li>${e("check")}Copy last week, or fill a day from the recommended roster</li>
      <li>${e("check")}Breaks are placed by the rules, never by hand</li>
      <li>${e("check")}Approved swaps update the sheet automatically</li>
      <li>${e("check")}Present, Late, Incomplete, Absent, On Leave, GPS Issue</li>
    </ul>
  </div>
  <div class="visual">${m}</div>
</section>

<section class="sec split rev" id="clock">
  <div class="copy">
    <p class="kicker">Anti-cheat clock-in</p>
    <h2>The right person, at the right store, at the right time.</h2>
    <ul class="ticks">
      <li>${e("qr")}A personal code on the store's counter screen, scanned with the staff's own phone</li>
      <li>${e("pin")}GPS inside a 100 m radius, or the punch is flagged</li>
      <li>${e("face")}Selfie matched to the profile photo, with head-turn liveness and spoof detection</li>
      <li>${e("clock")}Clock-in opens 60 minutes before the shift; mistakes go through a correction with photo evidence</li>
    </ul>
  </div>
  <div class="visual center">${d}</div>
</section>

<section class="sec alt split" id="approvals">
  <div class="copy">
    <p class="kicker">Leave, claims & approvals</p>
    <h2>Requests move by themselves, and nobody loses track.</h2>
    <ul class="ticks">
      <li>${e("check")}Stores: the Area Manager approves in one step</li>
      <li>${e("check")}Head office: direct boss first, then the People team</li>
      <li>${e("check")}Red badges show what's waiting for you</li>
      <li>${e("check")}Balances only change when leave is approved</li>
    </ul>
  </div>
  <div class="visual">${b}</div>
</section>

<section class="sec split rev" id="reports">
  <div class="copy">
    <p class="kicker">Reports</p>
    <h2>Attendance, labour cost and payroll always agree.</h2>
    <ul class="ticks">
      <li>${e("chart")}IPLH per store and per barista</li>
      <li>${e("chart")}Recommended vs scheduled hours from sales by hour</li>
      <li>${e("chart")}Monthly payroll summary with store incentive shared by hours</li>
      <li>${e("doc")}Excel export on every list and report</li>
    </ul>
  </div>
  <div class="visual">${y}</div>
</section>

<section class="sec alt" id="rules">
  <p class="kicker">Built on your rules</p>
  <h2>Your policies, written into the system</h2>
  <div class="grid3">${k.map(([s,a])=>`<article class="card rule"><h3>${s}</h3><p>${a}</p></article>`).join("")}</div>
  <p class="note">${e("info")}Every page has a built-in guide that explains it, with a diagram of its status flow.</p>
</section>

<section class="sec" id="roles">
  <p class="kicker">Roles</p>
  <h2>Everyone sees exactly what they need</h2>
  <div class="roles">${w.map(([s,a])=>`<div class="role"><b>${s}</b><span>${a}</span></div>`).join("")}</div>
  <div class="app-band">
    <div><p class="kicker">Staff phone app</p><h3>Installs from the browser. No app store.</h3></div>
    <ul>${$.map(s=>`<li>${e("check")}${s}</li>`).join("")}</ul>
  </div>
</section>

<section class="sec alt" id="faq">
  <p class="kicker">FAQ</p>
  <h2>Questions teams ask us</h2>
  <div class="faq">${M.map(([s,a],o)=>`<details ${o===0?"open":""}><summary>${s}${e("plus")}</summary><p>${a}</p></details>`).join("")}</div>
</section>

<section class="cta">
  <h2>See it running on your own stores.</h2>
  <p>We'll set up a demo with your stores, shifts and rules.</p>
  <a class="btn primary lg" href="${c}" target="_blank" rel="noopener">${e("wa")}Request a demo on WhatsApp</a>
</section>

<footer class="foot">
  <a class="brand dark" href="#top"><span class="logo">${e("logo")}</span>${n}</a>
  <span class="muted">Screens shown use sample data. © ${new Date().getFullYear()} ${n}</span>
</footer>`;if("IntersectionObserver"in window){const s=new IntersectionObserver(a=>a.forEach(o=>{o.isIntersecting&&(o.target.classList.add("in"),s.unobserve(o.target))}),{threshold:.12});document.querySelectorAll(".sec h2, .card, .visual, .role").forEach(a=>{a.classList.add("reveal"),s.observe(a)})}
