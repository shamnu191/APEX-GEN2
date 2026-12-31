/* Aurora navigation. No lookup, preference writes or destination preloads. */
(() => {
  'use strict';
  if (!document.body.classList.contains('aurora-ui')) return;
  const $ = id => document.getElementById(id);
  const normalize = value => String(value || '').normalize('NFKC').toLocaleLowerCase().trim();
  const trigger = $('auroraLauncherTrigger'), dialog = $('auroraLauncherDialog');

  if (trigger && dialog && !trigger.dataset.foldBound) {
    trigger.dataset.foldBound = 'true';
    const paper = dialog.querySelector('.paper'), left = paper.querySelector('.spine-left'), right = $('auroraModulePages');
    const tabs = $('auroraModuleList'), pages = $('auroraPageList'), title = $('auroraOpenModule');
    const search = $('auroraLauncherSearch'), closer = $('auroraLauncherClose');
    const scroller = $('apexMainContent'), bar = $('apexAuroraBar');
    const noMotion = matchMedia('(prefers-reduced-motion: reduce)');
    const ws = document.body.dataset.workspace, localId = document.body.dataset.sidebarUser;
    const currentMain = dialog.dataset.current;
    const mainSeed = JSON.parse($('auroraLauncherMains').textContent);
    const quick = window.ApexQuickModulesCache;
    const esc = s => String(s ?? '').replace(/[&<>"']/g, ch => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[ch]));
    const glass = () => bar.classList.toggle('scrolled', Math.max(window.scrollY, scroller?.scrollTop || 0) > 6);
    scroller?.addEventListener('scroll', glass, {passive:true});
    window.addEventListener('scroll', glass, {passive:true});
    glass();

    // Presentation keys only. A key in this table never creates a menu entry.
    // Lucide artwork from the supplied launcher. See docs/LAUNCHER_LICENSES.txt.
    const glyphs = {
    "Activity": "<path d=\"M22 12h-2.48a2 2 0 0 0-1.93 1.46l-2.35 8.36a.25.25 0 0 1-.48 0L9.24 2.18a.25.25 0 0 0-.48 0l-2.35 8.36A2 2 0 0 1 4.49 12H2\"/>",
    "ArrowRight": "<path d=\"M5 12h14\"/><path d=\"m12 5 7 7-7 7\"/>",
    "ArrowRightFromLine": "<path d=\"M3 5v14\"/><path d=\"M21 12H7\"/><path d=\"m15 18 6-6-6-6\"/>",
    "ArrowUpRight": "<path d=\"M7 7h10v10\"/><path d=\"M7 17 17 7\"/>",
    "Barcode": "<path d=\"M3 5v14\"/><path d=\"M8 5v14\"/><path d=\"M12 5v14\"/><path d=\"M17 5v14\"/><path d=\"M21 5v14\"/>",
    "Bell": "<path d=\"M10.268 21a2 2 0 0 0 3.464 0\"/><path d=\"M3.262 15.326A1 1 0 0 0 4 17h16a1 1 0 0 0 .74-1.673C19.41 13.956 18 12.499 18 8A6 6 0 0 0 6 8c0 4.499-1.411 5.956-2.738 7.326\"/>",
    "Box": "<path d=\"M21 8a2 2 0 0 0-1-1.73l-7-4a2 2 0 0 0-2 0l-7 4A2 2 0 0 0 3 8v8a2 2 0 0 0 1 1.73l7 4a2 2 0 0 0 2 0l7-4A2 2 0 0 0 21 16Z\"/><path d=\"m3.3 7 8.7 5 8.7-5\"/><path d=\"M12 22V12\"/>",
    "Boxes": "<path d=\"M2.97 12.92A2 2 0 0 0 2 14.63v3.24a2 2 0 0 0 .97 1.71l3 1.8a2 2 0 0 0 2.06 0L12 19v-5.5l-5-3-4.03 2.42Z\"/><path d=\"m7 16.5-4.74-2.85\"/><path d=\"m7 16.5 5-3\"/><path d=\"M7 16.5v5.17\"/><path d=\"M12 13.5V19l3.97 2.38a2 2 0 0 0 2.06 0l3-1.8a2 2 0 0 0 .97-1.71v-3.24a2 2 0 0 0-.97-1.71L17 10.5l-5 3Z\"/><path d=\"m17 16.5-5-3\"/><path d=\"m17 16.5 4.74-2.85\"/><path d=\"M17 16.5v5.17\"/><path d=\"M7.97 4.42A2 2 0 0 0 7 6.13v4.37l5 3 5-3V6.13a2 2 0 0 0-.97-1.71l-3-1.8a2 2 0 0 0-2.06 0l-3 1.8Z\"/><path d=\"M12 8 7.26 5.15\"/><path d=\"m12 8 4.74-2.85\"/><path d=\"M12 13.5V8\"/>",
    "Building": "<path d=\"M12 10h.01\"/><path d=\"M12 14h.01\"/><path d=\"M12 6h.01\"/><path d=\"M16 10h.01\"/><path d=\"M16 14h.01\"/><path d=\"M16 6h.01\"/><path d=\"M8 10h.01\"/><path d=\"M8 14h.01\"/><path d=\"M8 6h.01\"/><path d=\"M9 22v-3a1 1 0 0 1 1-1h4a1 1 0 0 1 1 1v3\"/><rect x=\"4\" y=\"2\" width=\"16\" height=\"20\" rx=\"2\"/>",
    "Building2": "<path d=\"M10 12h4\"/><path d=\"M10 8h4\"/><path d=\"M14 21v-3a2 2 0 0 0-4 0v3\"/><path d=\"M6 10H4a2 2 0 0 0-2 2v7a2 2 0 0 0 2 2h16a2 2 0 0 0 2-2V9a2 2 0 0 0-2-2h-2\"/><path d=\"M6 21V5a2 2 0 0 1 2-2h8a2 2 0 0 1 2 2v16\"/>",
    "CalendarCheck": "<path d=\"M8 2v4\"/><path d=\"M16 2v4\"/><rect width=\"18\" height=\"18\" x=\"3\" y=\"4\" rx=\"2\"/><path d=\"M3 10h18\"/><path d=\"m9 16 2 2 4-4\"/>",
    "CalendarClock": "<path d=\"M16 14v2.2l1.6 1\"/><path d=\"M16 2v4\"/><path d=\"M21 7.5V6a2 2 0 0 0-2-2H5a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h3.5\"/><path d=\"M3 10h5\"/><path d=\"M8 2v4\"/><circle cx=\"16\" cy=\"16\" r=\"6\"/>",
    "CalendarX": "<path d=\"M8 2v4\"/><path d=\"M16 2v4\"/><rect width=\"18\" height=\"18\" x=\"3\" y=\"4\" rx=\"2\"/><path d=\"M3 10h18\"/><path d=\"m14 14-4 4\"/><path d=\"m10 14 4 4\"/>",
    "ChartColumn": "<path d=\"M3 3v16a2 2 0 0 0 2 2h16\"/><path d=\"M18 17V9\"/><path d=\"M13 17V5\"/><path d=\"M8 17v-3\"/>",
    "ChartColumnIncreasing": "<path d=\"M13 17V9\"/><path d=\"M18 17V5\"/><path d=\"M3 3v16a2 2 0 0 0 2 2h16\"/><path d=\"M8 17v-3\"/>",
    "ChartNoAxesColumnDecreasing": "<path d=\"M5 21V3\"/><path d=\"M12 21V9\"/><path d=\"M19 21v-6\"/>",
    "ChartNoAxesCombined": "<path d=\"M12 16v5\"/><path d=\"M16 14v7\"/><path d=\"M20 10v11\"/><path d=\"m22 3-8.646 8.646a.5.5 0 0 1-.708 0L9.354 8.354a.5.5 0 0 0-.707 0L2 15\"/><path d=\"M4 18v3\"/><path d=\"M8 14v7\"/>",
    "ChartPie": "<path d=\"M21 12c.552 0 1.005-.449.95-.998a10 10 0 0 0-8.953-8.951c-.55-.055-.998.398-.998.95v8a1 1 0 0 0 1 1z\"/><path d=\"M21.21 15.89A10 10 0 1 1 8 2.83\"/>",
    "ChartSpline": "<path d=\"M3 3v16a2 2 0 0 0 2 2h16\"/><path d=\"M7 16c.5-2 1.5-7 4-7 2 0 2 3 4 3 2.5 0 4.5-5 5-7\"/>",
    "ChevronRight": "<path d=\"m9 18 6-6-6-6\"/>",
    "ClipboardCheck": "<rect width=\"8\" height=\"4\" x=\"8\" y=\"2\" rx=\"1\" ry=\"1\"/><path d=\"M16 4h2a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2h2\"/><path d=\"m9 14 2 2 4-4\"/>",
    "ClipboardList": "<rect width=\"8\" height=\"4\" x=\"8\" y=\"2\" rx=\"1\" ry=\"1\"/><path d=\"M16 4h2a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2h2\"/><path d=\"M12 11h4\"/><path d=\"M12 16h4\"/><path d=\"M8 11h.01\"/><path d=\"M8 16h.01\"/>",
    "ClipboardPen": "<path d=\"M16 4h2a2 2 0 0 1 2 2v2\"/><path d=\"M21.34 15.664a1 1 0 1 0-3.004-3.004l-5.01 5.012a2 2 0 0 0-.506.854l-.837 2.87a.5.5 0 0 0 .62.62l2.87-.837a2 2 0 0 0 .854-.506z\"/><path d=\"M8 22H6a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2h2\"/><rect x=\"8\" y=\"2\" width=\"8\" height=\"4\" rx=\"1\"/>",
    "Clock3": "<circle cx=\"12\" cy=\"12\" r=\"10\"/><path d=\"M12 6v6h4\"/>",
    "Container": "<path d=\"M22 7.7c0-.6-.4-1.2-.8-1.5l-6.3-3.9a1.72 1.72 0 0 0-1.7 0l-10.3 6c-.5.2-.9.8-.9 1.4v6.6c0 .5.4 1.2.8 1.5l6.3 3.9a1.72 1.72 0 0 0 1.7 0l10.3-6c.5-.3.9-1 .9-1.5Z\"/><path d=\"M10 21.9V14L2.1 9.1\"/><path d=\"m10 14 11.9-6.9\"/><path d=\"M14 19.8v-8.1\"/><path d=\"M18 17.5V9.4\"/>",
    "Database": "<ellipse cx=\"12\" cy=\"5\" rx=\"9\" ry=\"3\"/><path d=\"M3 5V19A9 3 0 0 0 21 19V5\"/><path d=\"M3 12A9 3 0 0 0 21 12\"/>",
    "Factory": "<path d=\"M12 16h.01\"/><path d=\"M16 16h.01\"/><path d=\"M3 19a2 2 0 0 0 2 2h14a2 2 0 0 0 2-2V8.5a.5.5 0 0 0-.769-.422l-4.462 2.844A.5.5 0 0 1 15 10.5v-2a.5.5 0 0 0-.769-.422L9.77 10.922A.5.5 0 0 1 9 10.5V5a2 2 0 0 0-2-2H5a2 2 0 0 0-2 2z\"/><path d=\"M8 16h.01\"/>",
    "FileBadge": "<path d=\"M13 22h5a2 2 0 0 0 2-2V8a2.4 2.4 0 0 0-.706-1.706l-3.588-3.588A2.4 2.4 0 0 0 14 2H6a2 2 0 0 0-2 2v3.3\"/><path d=\"M14 2v5a1 1 0 0 0 1 1h5\"/><path d=\"m7.69 16.479 1.29 4.88a.5.5 0 0 1-.698.591l-1.843-.849a1 1 0 0 0-.879.001l-1.846.85a.5.5 0 0 1-.692-.593l1.29-4.88\"/><circle cx=\"6\" cy=\"14\" r=\"3\"/>",
    "FilePlus2": "<path d=\"M11.35 22H6a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h8a2.4 2.4 0 0 1 1.706.706l3.588 3.588A2.4 2.4 0 0 1 20 8v5.35\"/><path d=\"M14 2v5a1 1 0 0 0 1 1h5\"/><path d=\"M14 19h6\"/><path d=\"M17 16v6\"/>",
    "FileText": "<path d=\"M6 22a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h8a2.4 2.4 0 0 1 1.704.706l3.588 3.588A2.4 2.4 0 0 1 20 8v12a2 2 0 0 1-2 2z\"/><path d=\"M14 2v5a1 1 0 0 0 1 1h5\"/><path d=\"M10 9H8\"/><path d=\"M16 13H8\"/><path d=\"M16 17H8\"/>",
    "Files": "<path d=\"M15 2h-4a2 2 0 0 0-2 2v11a2 2 0 0 0 2 2h8a2 2 0 0 0 2-2V8\"/><path d=\"M16.706 2.706A2.4 2.4 0 0 0 15 2v5a1 1 0 0 0 1 1h5a2.4 2.4 0 0 0-.706-1.706z\"/><path d=\"M5 7a2 2 0 0 0-2 2v11a2 2 0 0 0 2 2h8a2 2 0 0 0 1.732-1\"/>",
    "FolderCog": "<path d=\"M10.3 20H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h3.98a2 2 0 0 1 1.69.9l.66 1.2A2 2 0 0 0 12 6h8a2 2 0 0 1 2 2v3.3\"/><path d=\"m14.305 19.53.923-.382\"/><path d=\"m15.228 16.852-.923-.383\"/><path d=\"m16.852 15.228-.383-.923\"/><path d=\"m16.852 20.772-.383.924\"/><path d=\"m19.148 15.228.383-.923\"/><path d=\"m19.53 21.696-.382-.924\"/><path d=\"m20.772 16.852.924-.383\"/><path d=\"m20.772 19.148.924.383\"/><circle cx=\"18\" cy=\"18\" r=\"3\"/>",
    "FolderOpen": "<path d=\"m6 14 1.5-2.9A2 2 0 0 1 9.24 10H20a2 2 0 0 1 1.94 2.5l-1.54 6a2 2 0 0 1-1.95 1.5H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h3.9a2 2 0 0 1 1.69.9l.81 1.2a2 2 0 0 0 1.67.9H18a2 2 0 0 1 2 2v2\"/>",
    "Gauge": "<path d=\"m12 14 4-4\"/><path d=\"M3.34 19a10 10 0 1 1 17.32 0\"/>",
    "History": "<path d=\"M3 12a9 9 0 1 0 9-9 9.75 9.75 0 0 0-6.74 2.74L3 8\"/><path d=\"M3 3v5h5\"/><path d=\"M12 7v5l4 2\"/>",
    "Hospital": "<path d=\"M12 7v4\"/><path d=\"M14 21v-3a2 2 0 0 0-4 0v3\"/><path d=\"M14 9h-4\"/><path d=\"M18 11h2a2 2 0 0 1 2 2v6a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2v-9a2 2 0 0 1 2-2h2\"/><path d=\"M18 21V5a2 2 0 0 0-2-2H8a2 2 0 0 0-2 2v16\"/>",
    "KeyRound": "<path d=\"M2.586 17.414A2 2 0 0 0 2 18.828V21a1 1 0 0 0 1 1h3a1 1 0 0 0 1-1v-1a1 1 0 0 1 1-1h1a1 1 0 0 0 1-1v-1a1 1 0 0 1 1-1h.172a2 2 0 0 0 1.414-.586l.814-.814a6.5 6.5 0 1 0-4-4z\"/><circle cx=\"16.5\" cy=\"7.5\" r=\".5\" fill=\"currentColor\"/>",
    "LayoutGrid": "<rect width=\"7\" height=\"7\" x=\"3\" y=\"3\" rx=\"1\"/><rect width=\"7\" height=\"7\" x=\"14\" y=\"3\" rx=\"1\"/><rect width=\"7\" height=\"7\" x=\"14\" y=\"14\" rx=\"1\"/><rect width=\"7\" height=\"7\" x=\"3\" y=\"14\" rx=\"1\"/>",
    "ListChecks": "<path d=\"M13 5h8\"/><path d=\"M13 12h8\"/><path d=\"M13 19h8\"/><path d=\"m3 17 2 2 4-4\"/><path d=\"m3 7 2 2 4-4\"/>",
    "ListTree": "<path d=\"M8 5h13\"/><path d=\"M13 12h8\"/><path d=\"M13 19h8\"/><path d=\"M3 10a2 2 0 0 0 2 2h3\"/><path d=\"M3 5v12a2 2 0 0 0 2 2h3\"/>",
    "MapPin": "<path d=\"M20 10c0 4.993-5.539 10.193-7.399 11.799a1 1 0 0 1-1.202 0C9.539 20.193 4 14.993 4 10a8 8 0 0 1 16 0\"/><circle cx=\"12\" cy=\"10\" r=\"3\"/>",
    "Package": "<path d=\"M11 21.73a2 2 0 0 0 2 0l7-4A2 2 0 0 0 21 16V8a2 2 0 0 0-1-1.73l-7-4a2 2 0 0 0-2 0l-7 4A2 2 0 0 0 3 8v8a2 2 0 0 0 1 1.73z\"/><path d=\"M12 22V12\"/><polyline points=\"3.29 7 12 12 20.71 7\"/><path d=\"m7.5 4.27 9 5.15\"/>",
    "PackageCheck": "<path d=\"M12 22V12\"/><path d=\"m16 17 2 2 4-4\"/><path d=\"M21 11.127V8a2 2 0 0 0-1-1.73l-7-4a2 2 0 0 0-2 0l-7 4A2 2 0 0 0 3 8v8a2 2 0 0 0 1 1.729l7 4a2 2 0 0 0 2 .001l1.32-.753\"/><path d=\"M3.29 7 12 12l8.71-5\"/><path d=\"m7.5 4.27 8.997 5.148\"/>",
    "PackageMinus": "<path d=\"M12 22V12\"/><path d=\"M16 17h6\"/><path d=\"M21 13V8a2 2 0 0 0-1-1.73l-7-4a2 2 0 0 0-2 0l-7 4A2 2 0 0 0 3 8v8a2 2 0 0 0 1 1.729l7 4a2 2 0 0 0 2 .001l1.675-.955\"/><path d=\"M3.29 7 12 12l8.71-5\"/><path d=\"m7.5 4.27 8.997 5.148\"/>",
    "PackageOpen": "<path d=\"M12 22v-9\"/><path d=\"M15.17 2.21a1.67 1.67 0 0 1 1.63 0L21 4.57a1.93 1.93 0 0 1 0 3.36L8.82 14.79a1.655 1.655 0 0 1-1.64 0L3 12.43a1.93 1.93 0 0 1 0-3.36z\"/><path d=\"M20 13v3.87a2.06 2.06 0 0 1-1.11 1.83l-6 3.08a1.93 1.93 0 0 1-1.78 0l-6-3.08A2.06 2.06 0 0 1 4 16.87V13\"/><path d=\"M21 12.43a1.93 1.93 0 0 0 0-3.36L8.83 2.2a1.64 1.64 0 0 0-1.63 0L3 4.57a1.93 1.93 0 0 0 0 3.36l12.18 6.86a1.636 1.636 0 0 0 1.63 0z\"/>",
    "PackagePlus": "<path d=\"M12 22V12\"/><path d=\"M16 17h6\"/><path d=\"M19 14v6\"/><path d=\"M21 10.535V8a2 2 0 0 0-1-1.73l-7-4a2 2 0 0 0-2 0l-7 4A2 2 0 0 0 3 8v8a2 2 0 0 0 1 1.729l7 4a2 2 0 0 0 2 .001l1.675-.955\"/><path d=\"M3.29 7 12 12l8.71-5\"/><path d=\"m7.5 4.27 8.997 5.148\"/>",
    "PackageX": "<path d=\"M12 22V12\"/><path d=\"m16.5 14.5 5 5\"/><path d=\"m16.5 19.5 5-5\"/><path d=\"M21 10.5V8a2 2 0 0 0-1-1.73l-7-4a2 2 0 0 0-2 0l-7 4A2 2 0 0 0 3 8v8a2 2 0 0 0 1 1.729l7 4a2 2 0 0 0 2 .001l.13-.074\"/><path d=\"M3.29 7 12 12l8.71-5\"/><path d=\"m7.5 4.27 8.997 5.148\"/>",
    "ReceiptText": "<path d=\"M13 16H8\"/><path d=\"M14 8H8\"/><path d=\"M16 12H8\"/><path d=\"M4 3a1 1 0 0 1 1-1 1.3 1.3 0 0 1 .7.2l.933.6a1.3 1.3 0 0 0 1.4 0l.934-.6a1.3 1.3 0 0 1 1.4 0l.933.6a1.3 1.3 0 0 0 1.4 0l.933-.6a1.3 1.3 0 0 1 1.4 0l.934.6a1.3 1.3 0 0 0 1.4 0l.933-.6A1.3 1.3 0 0 1 19 2a1 1 0 0 1 1 1v18a1 1 0 0 1-1 1 1.3 1.3 0 0 1-.7-.2l-.933-.6a1.3 1.3 0 0 0-1.4 0l-.934.6a1.3 1.3 0 0 1-1.4 0l-.933-.6a1.3 1.3 0 0 0-1.4 0l-.933.6a1.3 1.3 0 0 1-1.4 0l-.934-.6a1.3 1.3 0 0 0-1.4 0l-.933.6a1.3 1.3 0 0 1-.7.2 1 1 0 0 1-1-1z\"/>",
    "RotateCcw": "<path d=\"M3 12a9 9 0 1 0 9-9 9.75 9.75 0 0 0-6.74 2.74L3 8\"/><path d=\"M3 3v5h5\"/>",
    "Scale": "<path d=\"M12 3v18\"/><path d=\"m19 8 3 8a5 5 0 0 1-6 0zV7\"/><path d=\"M3 7h1a17 17 0 0 0 8-2 17 17 0 0 0 8 2h1\"/><path d=\"m5 8 3 8a5 5 0 0 1-6 0zV7\"/><path d=\"M7 21h10\"/>",
    "ScanEye": "<path d=\"M3 7V5a2 2 0 0 1 2-2h2\"/><path d=\"M17 3h2a2 2 0 0 1 2 2v2\"/><path d=\"M21 17v2a2 2 0 0 1-2 2h-2\"/><path d=\"M7 21H5a2 2 0 0 1-2-2v-2\"/><circle cx=\"12\" cy=\"12\" r=\"1\"/><path d=\"M18.944 12.33a1 1 0 0 0 0-.66 7.5 7.5 0 0 0-13.888 0 1 1 0 0 0 0 .66 7.5 7.5 0 0 0 13.888 0\"/>",
    "Settings": "<path d=\"M9.671 4.136a2.34 2.34 0 0 1 4.659 0 2.34 2.34 0 0 0 3.319 1.915 2.34 2.34 0 0 1 2.33 4.033 2.34 2.34 0 0 0 0 3.831 2.34 2.34 0 0 1-2.33 4.033 2.34 2.34 0 0 0-3.319 1.915 2.34 2.34 0 0 1-4.659 0 2.34 2.34 0 0 0-3.32-1.915 2.34 2.34 0 0 1-2.33-4.033 2.34 2.34 0 0 0 0-3.831A2.34 2.34 0 0 1 6.35 6.051a2.34 2.34 0 0 0 3.319-1.915\"/><circle cx=\"12\" cy=\"12\" r=\"3\"/>",
    "Settings2": "<path d=\"M14 17H5\"/><path d=\"M19 7h-9\"/><circle cx=\"17\" cy=\"17\" r=\"3\"/><circle cx=\"7\" cy=\"7\" r=\"3\"/>",
    "ShieldCheck": "<path d=\"M20 13c0 5-3.5 7.5-7.66 8.95a1 1 0 0 1-.67-.01C7.5 20.5 4 18 4 13V6a1 1 0 0 1 1-1c2 0 4.5-1.2 6.24-2.72a1.17 1.17 0 0 1 1.52 0C14.51 3.81 17 5 19 5a1 1 0 0 1 1 1z\"/><path d=\"m9 12 2 2 4-4\"/>",
    "Ship": "<path d=\"M12 10.189V14\"/><path d=\"M12 2v3\"/><path d=\"M19 13V7a2 2 0 0 0-2-2H7a2 2 0 0 0-2 2v6\"/><path d=\"M19.38 20A11.6 11.6 0 0 0 21 14l-8.188-3.639a2 2 0 0 0-1.624 0L3 14a11.6 11.6 0 0 0 2.81 7.76\"/><path d=\"M2 21c.6.5 1.2 1 2.5 1 2.5 0 2.5-2 5-2 1.3 0 1.9.5 2.5 1s1.2 1 2.5 1c2.5 0 2.5-2 5-2 1.3 0 1.9.5 2.5 1\"/>",
    "ShoppingCart": "<circle cx=\"8\" cy=\"21\" r=\"1\"/><circle cx=\"19\" cy=\"21\" r=\"1\"/><path d=\"M2.05 2.05h2l2.66 12.42a2 2 0 0 0 2 1.58h9.78a2 2 0 0 0 1.95-1.57l1.65-7.43H5.12\"/>",
    "SlidersHorizontal": "<path d=\"M10 5H3\"/><path d=\"M12 19H3\"/><path d=\"M14 3v4\"/><path d=\"M16 17v4\"/><path d=\"M21 12h-9\"/><path d=\"M21 19h-5\"/><path d=\"M21 5h-7\"/><path d=\"M8 10v4\"/><path d=\"M8 12H3\"/>",
    "Split": "<path d=\"M16 3h5v5\"/><path d=\"M8 3H3v5\"/><path d=\"M12 22v-8.3a4 4 0 0 0-1.172-2.872L3 3\"/><path d=\"m15 9 6-6\"/>",
    "TableProperties": "<path d=\"M15 3v18\"/><rect width=\"18\" height=\"18\" x=\"3\" y=\"3\" rx=\"2\"/><path d=\"M21 9H3\"/><path d=\"M21 15H3\"/>",
    "Tag": "<path d=\"M12.586 2.586A2 2 0 0 0 11.172 2H4a2 2 0 0 0-2 2v7.172a2 2 0 0 0 .586 1.414l8.704 8.704a2.426 2.426 0 0 0 3.42 0l6.58-6.58a2.426 2.426 0 0 0 0-3.42z\"/><circle cx=\"7.5\" cy=\"7.5\" r=\".5\" fill=\"currentColor\"/>",
    "Tags": "<path d=\"M13.172 2a2 2 0 0 1 1.414.586l6.71 6.71a2.4 2.4 0 0 1 0 3.408l-4.592 4.592a2.4 2.4 0 0 1-3.408 0l-6.71-6.71A2 2 0 0 1 6 9.172V3a1 1 0 0 1 1-1z\"/><path d=\"M2 7v6.172a2 2 0 0 0 .586 1.414l6.71 6.71a2.4 2.4 0 0 0 3.191.193\"/><circle cx=\"10.5\" cy=\"6.5\" r=\".5\" fill=\"currentColor\"/>",
    "TrendingDown": "<path d=\"M16 17h6v-6\"/><path d=\"m22 17-8.5-8.5-5 5L2 7\"/>",
    "TriangleAlert": "<path d=\"m21.73 18-8-14a2 2 0 0 0-3.48 0l-8 14A2 2 0 0 0 4 21h16a2 2 0 0 0 1.73-3\"/><path d=\"M12 9v4\"/><path d=\"M12 17h.01\"/>",
    "Truck": "<path d=\"M14 18V6a2 2 0 0 0-2-2H4a2 2 0 0 0-2 2v11a1 1 0 0 0 1 1h2\"/><path d=\"M15 18H9\"/><path d=\"M19 18h2a1 1 0 0 0 1-1v-3.65a1 1 0 0 0-.22-.624l-3.48-4.35A1 1 0 0 0 17.52 8H14\"/><circle cx=\"17\" cy=\"18\" r=\"2\"/><circle cx=\"7\" cy=\"18\" r=\"2\"/>",
    "Users": "<path d=\"M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2\"/><path d=\"M16 3.128a4 4 0 0 1 0 7.744\"/><path d=\"M22 21v-2a4 4 0 0 0-3-3.87\"/><circle cx=\"9\" cy=\"7\" r=\"4\"/>",
    "Warehouse": "<path d=\"M18 21V10a1 1 0 0 0-1-1H7a1 1 0 0 0-1 1v11\"/><path d=\"M22 19a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V8a2 2 0 0 1 1.132-1.803l7.95-3.974a2 2 0 0 1 1.837 0l7.948 3.974A2 2 0 0 1 22 8z\"/><path d=\"M6 13h12\"/><path d=\"M6 17h12\"/>",
    "Waypoints": "<path d=\"m10.586 5.414-5.172 5.172\"/><path d=\"m18.586 13.414-5.172 5.172\"/><path d=\"M6 12h12\"/><circle cx=\"12\" cy=\"20\" r=\"2\"/><circle cx=\"12\" cy=\"4\" r=\"2\"/><circle cx=\"20\" cy=\"12\" r=\"2\"/><circle cx=\"4\" cy=\"12\" r=\"2\"/>",
    "Wheat": "<path d=\"M2 22 16 8\"/><path d=\"M3.47 12.53 5 11l1.53 1.53a3.5 3.5 0 0 1 0 4.94L5 19l-1.53-1.53a3.5 3.5 0 0 1 0-4.94Z\"/><path d=\"M7.47 8.53 9 7l1.53 1.53a3.5 3.5 0 0 1 0 4.94L9 15l-1.53-1.53a3.5 3.5 0 0 1 0-4.94Z\"/><path d=\"M11.47 4.53 13 3l1.53 1.53a3.5 3.5 0 0 1 0 4.94L13 11l-1.53-1.53a3.5 3.5 0 0 1 0-4.94Z\"/><path d=\"M20 2h2v2a4 4 0 0 1-4 4h-2V6a4 4 0 0 1 4-4Z\"/><path d=\"M11.47 17.47 13 19l-1.53 1.53a3.5 3.5 0 0 1-4.94 0L5 19l1.53-1.53a3.5 3.5 0 0 1 4.94 0Z\"/><path d=\"M15.47 13.47 17 15l-1.53 1.53a3.5 3.5 0 0 1-4.94 0L9 15l1.53-1.53a3.5 3.5 0 0 1 4.94 0Z\"/><path d=\"M19.47 9.47 21 11l-1.53 1.53a3.5 3.5 0 0 1-4.94 0L13 11l1.53-1.53a3.5 3.5 0 0 1 4.94 0Z\"/>",
    "Workflow": "<rect width=\"8\" height=\"8\" x=\"3\" y=\"3\" rx=\"2\"/><path d=\"M7 11v4a2 2 0 0 0 2 2h4\"/><rect width=\"8\" height=\"8\" x=\"13\" y=\"13\" rx=\"2\"/>"
  };
    const artwork = {
    "admin": ["ShieldCheck","ink"],
    "admin.dashboard": ["ScanEye","purple"],
    "admin.modify_modules": ["Settings2","blue"],
    "admin.stock_activity": ["Activity","jade"],
    "admin.users": ["Users","blue"],
    "admin_inventory_removal.index": ["PackageMinus","orange"],
    "analytics": ["ChartNoAxesCombined","purple"],
    "asn_booking.index": ["CalendarCheck","jade"],
    "auto_allocation.hub": ["Split","purple"],
    "celiac_denominations.index": ["Scale","purple"],
    "celiac_hospitals.index": ["Hospital","violet"],
    "celiac_notes.index": ["Wheat","jade"],
    "damage_reports.list_reports": ["TriangleAlert","orange"],
    "damage_samples.index": ["PackageMinus","orange"],
    "delivery_notes.list_notes": ["FileText","blue"],
    "delivery_request_approval": ["ClipboardCheck","violet"],
    "delivery_requests.approval_list": ["ClipboardCheck","violet"],
    "delivery_requests.list_requests": ["Truck","sky"],
    "delivery_requests.operations_requests": ["ClipboardList","purple"],
    "delivery_requests.request_page": ["Truck","blue"],
    "document_admin": ["Settings","ink"],
    "documents.settings_page": ["FolderCog","sky"],
    "hospital_return.index": ["RotateCcw","jade"],
    "expired_return.index": ["PackageX","orange"],
    "expired_stock.index": ["CalendarX","orange"],
    "facility_types.list_types": ["Building","sky"],
    "factory": ["Factory","jade"],
    "factory.order_requests": ["ClipboardCheck","orange"],
    "flow.dispatch_requests": ["ClipboardList","violet"],
    "flow.dispatched": ["Truck","blue"],
    "flow.finished": ["Boxes","jade"],
    "flow.materials": ["ChartNoAxesColumnDecreasing","orange"],
    "flow.production": ["Factory","blue"],
    "flow.production_lines": ["Workflow","jade"],
    "flow.quality": ["ShieldCheck","orange"],
    "flow.raw_materials": ["Boxes","orange"],
    "flow.reports": ["ChartColumn","purple"],
    "flow.shipping": ["PackageCheck","jade"],
    "flow.teams": ["Users","blue"],
    "guarantee_letters.index": ["FileBadge","purple"],
    "hospital_codes.list_codes": ["Barcode","ink"],
    "hospitals.list_hospitals": ["Hospital","blue"],
    "independent.integration_status": ["Waypoints","jade"],
    "independent.life_permissions": ["KeyRound","orange"],
    "inventory": ["Package","jade"],
    "inventory.add_receipt": ["PackagePlus","jade"],
    "inventory.inventory_summary": ["ChartPie","blue"],
    "inventory.item_analysis": ["ChartSpline","purple"],
    "inventory.list_inventory": ["Package","jade"],
    "inventory.movement_history": ["History","jade"],
    "inventory.pending_allocation": ["MapPin","purple"],
    "inventory_entry_list.index": ["ListTree","blue"],
    "inventory_reset.index": ["RotateCcw","orange"],
    "invoices": ["ReceiptText","blue"],
    "invoices.add_invoice": ["FilePlus2","jade"],
    "invoices.bulk_entry": ["Files","sky"],
    "invoices.list_invoices": ["ReceiptText","purple"],
    "item_commitments.index": ["Files","sky"],
    "item_types.list_item_types": ["Tags","jade"],
    "items.list_items": ["Package","jade"],
    "life:items.list_items": ["Boxes","jade"],
    "life:warehouse_stock_holdings.list_holdings": ["Boxes","sky"],
    "locations.list_locations": ["MapPin","orange"],
    "master_data": ["Database","purple"],
    "minimum_stock.list_levels": ["Gauge","orange"],
    "notifications": ["Bell","orange"],
    "notifications.list_notifications": ["Bell","orange"],
    "operations": ["Workflow","jade"],
    "operations.booked_qty": ["CalendarClock","orange"],
    "operations.order_tracking": ["FileText","blue"],
    "operations_stock_holdings.list_holdings": ["Package","sky"],
    "po_types.list_types": ["Tag","purple"],
    "procurement": ["ShoppingCart","orange"],
    "procurement.my_orders": ["ClipboardPen","blue"],
    "procurement.new_order_request": ["FilePlus2","jade"],
    "procurement.open_orders": ["FolderOpen","sky"],
    "procurement.pending_orders": ["Clock3","orange"],
    "procurement.procurement_analytics": ["ChartNoAxesCombined","purple"],
    "procurement.purchase_orders": ["Files","purple"],
    "procurement.shortfall_orders": ["TrendingDown","orange"],
    "raw.delivery": ["Container","blue"],
    "raw.requests": ["Container","blue"],
    "ready_to_ship.list_ready": ["Ship","jade"],
    "request_report.index": ["ChartColumnIncreasing","blue"],
    "shipments": ["Truck","sky"],
    "shipments.upcoming_shipments": ["Truck","sky"],
    "shortage_reports.list_reports": ["ChartNoAxesColumnDecreasing","purple"],
    "stock_adjustment.index": ["SlidersHorizontal","violet"],
    "suppliers.list_suppliers": ["Building2","blue"],
    "table_layouts.manager": ["TableProperties","sky"],
    "tasks": ["ListChecks","violet"],
    "tasks.list_tasks": ["ListChecks","violet"],
    "transfer_out.list_transfers": ["ArrowRightFromLine","blue"],
    "warehouse": ["Warehouse","blue"],
    "warehouse_3d": ["Box","sky"],
    "warehouse_map.warehouse_map": ["Box","sky"],
    "warehouse_receipts.list_receipts": ["PackageOpen","jade"],
    "warehouse_stock_holdings.list_holdings": ["PackageCheck","jade"],
    "warehouses.list_warehouses": ["Warehouse","blue"]
  };
    const menuSections = {
    "healthcare:admin": [["Accounts & settings","admin.users","independent.life_permissions","documents.settings_page","admin.modify_modules","table_layouts.manager"],["Activity","independent.integration_status","admin.dashboard","admin.stock_activity"],["Data management","admin_inventory_removal.index","inventory_reset.index"]],
    "healthcare:inventory": [["Stock","inventory.list_inventory","inventory.inventory_summary","stock_adjustment.index","damage_samples.index"],["Receipts & returns","inventory.add_receipt","inventory_entry_list.index","inventory.pending_allocation","hospital_return.index","expired_return.index","expired_stock.index"],["Reports","item_commitments.index","inventory.item_analysis","inventory.movement_history"]],
    "healthcare:master_data": [["Items & suppliers","items.list_items","item_types.list_item_types","suppliers.list_suppliers","minimum_stock.list_levels","po_types.list_types","celiac_denominations.index"],["Facilities","facility_types.list_types","hospitals.list_hospitals","hospital_codes.list_codes","celiac_hospitals.index"],["Storage","warehouses.list_warehouses","locations.list_locations"]],
    "healthcare:operations": [["Orders & stock","operations.order_tracking","operations_stock_holdings.list_holdings","auto_allocation.hub"],["Deliveries","delivery_requests.request_page","asn_booking.index","operations.booked_qty","delivery_requests.operations_requests","delivery_notes.list_notes","celiac_notes.index"],["Reports & billing","request_report.index","invoices.list_invoices"]],
    "healthcare:procurement": [["Purchasing","procurement.my_orders","procurement.new_order_request","procurement.purchase_orders"],["Order status","procurement.pending_orders","procurement.open_orders","procurement.shortfall_orders","ready_to_ship.list_ready"]],
    "healthcare:warehouse": [["Receiving & stock","warehouse_receipts.list_receipts","raw.requests","warehouse_stock_holdings.list_holdings"],["Deliveries","delivery_requests.list_requests","transfer_out.list_transfers","guarantee_letters.index"],["Reports","damage_reports.list_reports","shortage_reports.list_reports"]],
    "life:factory": [["Materials & production","flow.materials","flow.production"],["Quality & output","flow.quality","flow.finished","flow.reports"]],
    "life:inventory": [["Stock","inventory.list_inventory","inventory.inventory_summary","stock_adjustment.index"],["Materials & receipts","raw.delivery","inventory.add_receipt","inventory.pending_allocation"],["Reports","inventory.item_analysis","inventory.movement_history"]],
    "life:invoices": [["Invoices","invoices.list_invoices","invoices.add_invoice","invoices.bulk_entry"]],
    "life:master_data": [["Manufacturing","items.list_items","flow.raw_materials","flow.production_lines","flow.teams"],["Items & purchasing","item_types.list_item_types","suppliers.list_suppliers","po_types.list_types","minimum_stock.list_levels"],["Facilities & storage","hospitals.list_hospitals","hospital_codes.list_codes","warehouses.list_warehouses","locations.list_locations"]],
    "life:operations": [["Orders","factory.order_requests","operations.order_tracking"],["Deliveries","operations.booked_qty"]],
    "life:procurement": [["Purchasing","procurement.my_orders","procurement.new_order_request","procurement.purchase_orders"],["Order status","procurement.pending_orders","procurement.open_orders","procurement.shortfall_orders","ready_to_ship.list_ready"]],
    "life:warehouse": [["Receipts & transfers","warehouse_receipts.list_receipts","warehouse_stock_holdings.list_holdings","transfer_out.list_transfers"],["Dispatch","flow.dispatch_requests","flow.shipping","flow.dispatched"],["Reports","damage_reports.list_reports","shortage_reports.list_reports"]]
  };
    const icon = key => '<svg class="svg" viewBox="0 0 24 24" aria-hidden="true">' + glyphs[key] + '</svg>';
    const design = (id, fallback) => {
      const pair = artwork[ws+':'+id] || artwork[id];
      const [glyph,tint] = Array.isArray(pair) ? pair : [fallback,'jade'];
      return {glyph,tint};
    };
    const local = path => typeof path === 'string' && /^\/(?![\\/])/.test(path) &&
      !/[\u0000-\u001f\\]/.test(path) && (ws === 'life') === /^\/life(?:\/|$)/.test(path);
    const token = row => row.key.split('::').pop();
    const auth = meta => meta && meta.workspace === ws && String(meta.user_id) === localId &&
      meta.cache_scope && meta.catalog_revision && Array.isArray(meta.catalog) && Array.isArray(meta.groups);
    let bootstrap;
    try { bootstrap = quick?.metadata || JSON.parse($('apexQuickModulesState').textContent); } catch (_) {}
    const owner = auth(bootstrap) ? [ws,localId,bootstrap.cache_scope].join(':') : '';
    const prefix = 'apex-launcher:0377:', cacheKey = prefix + owner;
    const version = (meta,mains) => JSON.stringify([meta.catalog_revision,mains]);
    const poolKey = Symbol.for('apex.aurora.launcher.0377');
    let host = window;
    try { if (parent.ApexTabHost) host = parent; } catch (_) {}
    const currentKeys = new Set((bootstrap?.catalog || []).filter(row => row.active).map(row => row.alias_for || row.key));
    let observed = bootstrap, blocked = !owner, switching = false, rendered = null;
    let active = null, opener = null, motion = [], run = 0, closing = false;
    let intent = 0, lastMoved = 0, lastX = 0, lastY = 0, pending = '';
    const clearIntent = () => { clearTimeout(intent); intent = 0; pending = ''; };
    const activeTab = () => tabs.querySelector('[aria-selected=true]');
    const purge = (all=false) => {
      try {
        if (all) {
          for (const k of Object.keys(sessionStorage)) if (k.startsWith(prefix)) sessionStorage.removeItem(k);
        } else sessionStorage.removeItem(cacheKey);
      } catch (_) {}
    };

    // The session entry is a compact layout of catalog indexes. It contains no
    // user data, active markers, HTML or independently actionable URLs. Rebind
    // and verify each index against this response, even on a warm restore.
    function compile(meta, mains, revision) {
      const indices = new Map(meta.catalog.map((row,i) => [row.key,i]));
      const allowed = new Map(), seen = new Set();
      for (const group of meta.groups) {
        const rows = [];
        for (const link of group.destinations) {
          const i = indices.get(link.key), row = meta.catalog[i];
          if (!row || row.parent_key !== group.key || row.alias_for || !local(row.url) || seen.has(row.url)) continue;
          seen.add(row.url);
          rows.push(i);
        }
        allowed.set(group.key,rows);
      }
      // Retain newly introduced links even if the authorized catalog has no shortcut group.
      meta.catalog.forEach((row,i) => {
        if (!row.alias_for && local(row.url) && !seen.has(row.url)) {
          const key = row.parent_key;
          if (!allowed.has(key)) allowed.set(key,[]);
          allowed.get(key).push(i);
          seen.add(row.url);
        }
      });
      const specs = mains.filter(m => local(m[2]));
      const sections = key => menuSections[ws+':'+key] || [];
      function makePlan([key,,,custom]) {
        const remaining = new Set(allowed.get(key)), layout = [];
        const definitions = sections(key);
        if (custom) {
          // Explicit link order takes priority, including across section boundaries.
          for (const index of remaining) {
            const group = definitions.findIndex(([, ...ids]) => ids.includes(token(meta.catalog[index])));
            if (layout.at(-1)?.[0] !== group) layout.push([group]);
            layout.at(-1).push(index);
          }
          return layout;
        }
        definitions.forEach(([, ...ids],section) => {
          const row = [section];
          for (const id of ids) {
            for (const i of remaining) if (token(meta.catalog[i]) === id) {
              row.push(i); remaining.delete(i);
            }
          }
          if (row.length > 1) layout.push(row);
        });
        if (remaining.size) layout.push([-1,...remaining]);
        return layout;
      }
      function valid(plan) {
        return Array.isArray(plan) && plan.length === specs.length && plan.every((groups,n) => {
          const [key,,,custom] = specs[n], source = allowed.get(key) || [], rest = new Set(source);
          const defs = sections(key);
          let k = 0;
          return Array.isArray(groups) && groups.every(group => {
            if (!Array.isArray(group) || group.length < 2) return false;
            const [s,...entries] = group;
            if (!Number.isInteger(s) || s < -1 || s >= defs.length) return false;
            return entries.every(i => rest.delete(i) && (!custom || source[k++] === i) &&
              (s < 0 ? !defs.some(d => d.includes(token(meta.catalog[i]))) : defs[s].includes(token(meta.catalog[i]))));
          }) && rest.size === 0;
        });
      }
      let plan;
      try {
        const record = JSON.parse(sessionStorage.getItem(cacheKey));
        if (record?.revision === revision && valid(record.plan)) plan = record.plan;
      } catch (_) {}
      if (!plan) {
        plan = specs.map(makePlan);
        try { sessionStorage.setItem(cacheKey,JSON.stringify({revision,plan})); } catch (_) {}
      }
      return specs.map(([id,name,url],n) => {
        const groups = plan[n].map(([s,...links]) => ({
          label: sections(id)[s]?.[0] || (plan[n].length > 1 ? 'Other pages' : links.length === 1 ? 'Quick access' : 'Pages'),
          links: links.map(index => {
            const row = meta.catalog[index], pageName = row.page_name || row.name;
            return {key:row.key,id:token(row),name:pageName,url:row.url,...design(token(row),'FileText'),
              match:normalize([name,pageName,row.description].join(' '))};
          })
        }));
        return {id,name,url,groups,...design(id,'LayoutGrid')};
      });
    }

    // Store plain data, never a frame, document, DOM node or event handler on
    // the host. A newly authenticated document supersedes suspended siblings.
    function publish(meta, mains) {
      const revision = version(meta,mains), old = host[poolKey];
      if (old?.owner === owner && old.revision === revision) return;
      const record = {owner,revision,catalog:meta.catalog_revision,mains,modules:compile(meta,mains,revision)};
      host[poolKey] = host === window ? record : host.structuredClone(record);
    }
    if (!blocked) {
      try {
        for (const k of Object.keys(sessionStorage)) {
          if (k.startsWith(prefix+ws+':') && k !== cacheKey) sessionStorage.removeItem(k);
        }
      } catch (_) {}
      publish(bootstrap,mainSeed);
    }
    function currentMenu() {
      if (blocked || switching || host.ApexTabHost?.leaving || window.ApexTabActivity?.active === false) return null;
      const latest = quick?.metadata || bootstrap;
      if (!auth(latest) || latest.cache_scope !== bootstrap.cache_scope || host[poolKey]?.owner !== owner) return null;
      // A Quick Modules save can deliver a newer authorized catalog on this very document.
      if (latest !== observed) {
        if (latest.catalog_revision !== observed.catalog_revision && latest.catalog_revision !== host[poolKey].catalog) {
          const hubs = new Map((latest.tab_hubs || []).map(m => [m.key,m.url]));
          // A shortcut response can omit tab_hubs. Match only current authorized
          // groups. A formerly single destination may now have an overview.
          const prior = new Map(host[poolKey].mains.map(row => [row[0],row]));
          const refreshed = latest.groups.map(g => {
            const previous = prior.get(g.key);
            const overview = hubs.get(g.key) || dialog.dataset.hub.replace('__main__',encodeURIComponent(g.key));
            return [g.key,g.name,g.destinations.length === 1 ? g.destinations[0].url : overview,!!previous?.[3]];
          });
          publish(latest,refreshed);
        }
        observed = latest;
      }
      return host[poolKey];
    }

    function marker(menu) {
      const links = menu.flatMap(m => m.groups.flatMap(g => g.links));
      const samePath = links.filter(p => p.url.split(/[?#]/)[0] === location.pathname);
      const match = samePath.find(p => p.url === location.pathname + location.search + location.hash) ||
        samePath.find(p => p.url.endsWith(location.hash) && location.hash) ||
        samePath.find(p => currentKeys.has(p.key)) || links.find(p => currentKeys.has(p.key));
      return match?.key;
    }
    let visible = [], pageKey;
    function update(m, animate=true) {
      clearIntent();
      if (m === active) return;
      active = m;
      for (const b of tabs.children) {
        const chosen = b.dataset.select === m?.id;
        b.tabIndex = chosen ? 0 : -1;
        b.setAttribute('aria-selected',String(chosen));
      }
      title.hidden = !m;
      if (!m) {
        title.removeAttribute('href');
        right.removeAttribute('aria-labelledby');
        pages.innerHTML = '<p class="aurora-no-matches" role="status">No matching modules are available.</p>';
        return;
      }
      right.setAttribute('aria-labelledby','auroraSelect-'+m.id);
      title.href = m.url;
      title.classList.toggle('long',m.name.length > 16);
      title.setAttribute('aria-label','Open '+m.name+' main page');
      title.dataset.tint = m.tint;
      title.innerHTML = icon(m.glyph)+'<span>'+esc(m.name)+'</span>'+icon('ArrowUpRight');
      const count = m.groups.reduce((n,g) => n+g.links.length,0);
      pages.style.setProperty('--groups',Math.max(1,m.groups.length));
      pages.style.setProperty('--pages',Math.max(1,count));
      pages.innerHTML = m.groups.map(g => '<section class="page-group"><h3>'+esc(g.label)+'</h3>'+
        g.links.map(p => '<a class="page-link aurora-launcher-item" data-to="'+esc(p.id)+'" data-tint="'+p.tint+
          '" href="'+esc(p.url)+'"'+(p.key === pageKey ? ' aria-current="page"' : '')+'>'+
          icon(p.glyph)+'<span>'+esc(p.name)+'</span>'+icon('ArrowRight')+'</a>').join('')+'</section>').join('');
      pages.scrollTop = 0;
      pages.classList.remove('swap');
      if (animate && !noMotion.matches) { void pages.offsetHeight; pages.classList.add('swap'); }
    }
    function render(menu, terms=[]) {
      const selected = pageKey && menu.find(m => m.groups.some(g => g.links.some(p => p.key === pageKey)));
      visible = terms.length ? menu.map(m => ({...m,groups:m.groups.map(g => ({...g,
        links:g.links.filter(p => terms.every(term => p.match.includes(term)))})).filter(g => g.links.length)}))
        .filter(m => m.groups.length || terms.every(term => normalize(m.name).includes(term))) : menu;
      tabs.style.setProperty('--module-count',Math.max(1,visible.length));
      tabs.innerHTML = visible.map(m => '<button type="button" role="tab" class="menu-tab" data-tint="'+m.tint+
        '" id="auroraSelect-'+esc(m.id)+'" data-select="'+esc(m.id)+'" aria-controls="auroraModulePages" tabindex="-1">'+
        icon(m.glyph)+'<span>'+esc(m.name)+'</span>'+icon('ChevronRight')+'</button>').join('');
      active = null;
      const best = terms.length ? visible.find(m => terms.every(t => normalize(m.name).includes(t))) :
        visible.find(m => m.id === (selected?.id || currentMain));
      update(best || visible[0],false);
      tabs.scrollTop = 0;
    }
    function centerFocus(b) {
      if (!b) return;
      b.focus({preventScroll:true});
      const box = b.closest('.pane-scroll');
      if (!box) return;
      const r = b.getBoundingClientRect(), c = box.getBoundingClientRect();
      if (r.top < c.top) box.scrollTop += r.top-c.top-3;
      if (r.bottom > c.bottom) box.scrollTop += r.bottom-c.bottom+3;
    }
     // Move the spine from the real button's position. The panels rotate on
 // opposite hinges, so the center crease stays continuous throughout.
 function stopMotion(){
    run++;for(const a of motion)a.cancel();
    motion=[];dialog.classList.remove('moving','folding');
 }
 function fold(reverse,done){
    stopMotion();
    if(noMotion.matches||typeof paper.animate!=='function'){done();return}
    const t=trigger.getBoundingClientRect(),r=paper.getBoundingClientRect(),axis=left.getBoundingClientRect().right;
    const dx=t.left+t.width/2-axis,dy=t.top+t.height/2-(r.top+r.height/2);
    const f=Math.min(.31,t.width/r.width*1.22),fh=Math.min(.13,t.height/r.height);
    const offsets=[0,.19,.48,.77,1];
    // The folded sheet lifts, widens and relaxes flat as it reaches the center.
    const transforms=[
      [1, f,fh,-28,0], [.83,.43,.28,-24,-1.3], [.32,.83,.78,-11,-.45],
      [-.01,1.003,1.004,1,.06], [0,1,1,0,0]
    ].map(([travel,sx,sy,rx,rz],i)=>({
        offset:offsets[i],
        transform:`translate3d(${dx*travel}px,${dy*travel}px,0) rotateX(${rx}deg) rotateZ(${rz}deg) scale(${sx},${sy})`,
        opacity:i===0?0:1
    }));
    const side=sign=>[55,66,38,6,0].map((degrees,i)=>({offset:offsets[i],transform:`rotateY(${sign*degrees}deg)`}));
    const timing={duration:reverse?245:480,easing:'cubic-bezier(.33,.1,.22,1)',direction:reverse?'reverse':'normal',fill:'both'};
    dialog.classList.add('moving');dialog.classList.toggle('folding',reverse);
    const id=run;
    motion=[paper.animate(transforms,timing),left.animate(side(-1),timing),right.animate(side(1),timing)];
    Promise.all(motion.map(anim=>anim.finished)).then(()=>{
       if(run!==id)return;stopMotion();done();
    }).catch(()=>{ /* An interrupted navigation owns the next frame. */ });
 }
    let filtered = false, savedScroll;
    function hide(restore=false) {
      clearIntent();
      stopMotion();
      closing = false;
      if (dialog.open) dialog.close();
      trigger.setAttribute('aria-expanded','false');
      if (restore) {
        (opener?.isConnected && opener.getClientRects().length ? opener : trigger).focus({preventScroll:true});
        if (savedScroll && scroller) {
          scroller.scrollTop = savedScroll[0];
          scroller.scrollLeft = savedScroll[1];
        }
      }
      opener = savedScroll = null;
    }
    function close() {
      if (closing || !dialog.open) return;
      closing = true;
      clearIntent();
      fold(true,() => hide(true));
    }
    function startSearch(value='') {
      search.hidden = false;
      search.focus({preventScroll:true});
      if (value) search.value = value;
      else search.select();
    }
    function filter() {
      const pool = currentMenu();
      if (!pool) return hide();
      rendered = pool;
      const terms = normalize(search.value).split(/\s+/).filter(Boolean);
      filtered = !!terms.length;
      render(pool.modules,terms);
    }
    const launchSearchButton = $('auroraLauncherRun');
    launchSearchButton?.addEventListener('click',filter);
    function show(withSearch=false) {
      if (dialog.open && !closing) { if (withSearch) startSearch(); return; }
      if (closing) hide(true);
      const pool = currentMenu();
      if (!pool || typeof dialog.showModal !== 'function') {
        if (!blocked && !switching && window.ApexTabActivity?.active !== false) location.assign(dialog.dataset.fallback);
        return;
      }
      opener = document.activeElement === document.body ? trigger : document.activeElement;
      savedScroll = scroller && [scroller.scrollTop,scroller.scrollLeft];
      for (const id of ['workspaceProfileButton','apexTasksInbox','apexQuickJump']) {
        const b = $(id);
        if (b?.getAttribute('aria-expanded') === 'true') b.click();
      }
      for (const id of ['refModuleSearchResults','notificationPanel']) {
        const panel = $(id);
        if (panel && !panel.hidden) { panel.hidden = true; panel.dispatchEvent(new Event('workspace-overlay-dismiss')); }
      }
      $('notificationBell')?.setAttribute('aria-expanded','false');
      lastMoved = 0;
      search.value = '';
      search.hidden = !withSearch;
      const key = marker(pool.modules);
      if (rendered !== pool || filtered || key !== pageKey) {
        pageKey = key;
        rendered = pool;
        render(pool.modules);
      } else {
        update(visible.find(m => m.groups.some(g => g.links.some(p => p.key === key))) ||
          visible.find(m => m.id === currentMain) || visible[0],false);
        pages.classList.remove('swap');
        pages.scrollTop = tabs.scrollTop = 0;
      }
      filtered = false;
      trigger.setAttribute('aria-expanded','true');
      dialog.showModal();
      centerFocus(withSearch ? search : activeTab() || closer);
      fold(false,() => {});
    }
    const choose = b => update(visible.find(m => m.id === b.dataset.select));
    trigger.addEventListener('click',() => dialog.open && !closing ? close() : show());
    closer.addEventListener('click',close);
    dialog.addEventListener('click',e => { if (e.target === dialog) close(); });
    dialog.addEventListener('cancel',e => { e.preventDefault(); close(); });
    dialog.addEventListener('close',() => { if (!dialog.open) hide(); });
    tabs.addEventListener('click',e => {
      const b = e.target.closest('[data-select]');
      if (!b || closing) return;
      choose(b);
      centerFocus(b);
    });
    // Own the click before the tab controller captures it. Its guarded jump
    // also checks dirty editors in the initial document.write / about:blank
    // frame, where a browser may not emit a cancelable Navigation API event.
    window.addEventListener('click',e => {
      if (!dialog.open || !dialog.contains(e.target)) return;
      const link = e.target.closest('a.aurora-launcher-item[href]');
      if (!link) return;
      if (closing || rendered !== currentMenu()) {
        e.preventDefault(); e.stopImmediatePropagation(); hide(); return;
      }
      if (e.defaultPrevented || e.button !== 0 || e.ctrlKey || e.metaKey || e.shiftKey || e.altKey) return;
      const menu = rendered, destination = link.href;
      hide();
      const current = () => menu === currentMenu() && !dialog.open && link.href === destination;
      if (window.ApexJumpNavigate) {
        e.preventDefault();
        void window.ApexJumpNavigate(destination,current);
      } else if (window.ApexWorkspaceSwitch?.hasUnsavedChanges?.() && window.erpDiscard) {
        e.preventDefault();
        void window.erpDiscard().then(ok => { if (ok && current()) location.assign(destination); });
      }
    },true);

    // Give diagonal movement towards the visible page list a longer grace period.
    tabs.addEventListener('pointermove',e => {
      if (e.pointerType !== 'mouse' || e.buttons || closing || !dialog.open) return;
      const b = e.target.closest('[data-select]'), now = performance.now();
      const crossing = now-lastMoved < 95 && e.clientX-lastX > 1.5 && e.clientX-lastX > Math.abs(e.clientY-lastY)*.38;
      lastX = e.clientX; lastY = e.clientY; lastMoved = now;
      if (!b || b.dataset.select === active?.id) { clearIntent(); return; }
      if (pending === b.dataset.select && intent && !crossing) return;
      clearIntent();
      pending = b.dataset.select;
      intent = setTimeout(() => {
        if (!dialog.open || closing || !b.matches(':hover')) return;
        const keepFocus = tabs.contains(document.activeElement) || pages.contains(document.activeElement);
        choose(b);
        if (keepFocus) b.focus({preventScroll:true});
      },crossing ? 200 : 65);
    });
    for (const type of ['pointerleave','pointerdown','scroll']) tabs.addEventListener(type,clearIntent,{passive:true});
    right.addEventListener('pointerenter',clearIntent);

    const editable = target => target.closest?.('input,textarea,select,[contenteditable]:not([contenteditable=false]),[role=textbox],[role=combobox]');
    document.addEventListener('keydown',e => {
      if (e.defaultPrevented || e.altKey || e.isComposing || e.repeat && !dialog.open) return;
      const k = e.key, find = (e.ctrlKey || e.metaKey) && k.toLowerCase() === 'k';
      const plain = !e.ctrlKey && !e.metaKey;
      if (!dialog.open) {
        if (!find || editable(e.target) ||
            document.querySelector('.erp-modal.open,dialog[open],[role=dialog][aria-modal=true]:not([hidden]):not([aria-hidden=true])')) return;
        e.preventDefault(); e.stopImmediatePropagation();
        show(true);
        return;
      }
      if (!dialog.contains(e.target)) return;
      if (k === 'Tab') {
        e.preventDefault();
        const list = [search,search.hidden?null:launchSearchButton,activeTab(),title,closer,...pages.querySelectorAll('a[href]')].filter(b => b && !b.hidden);
        const start = list.indexOf(document.activeElement);
        centerFocus(list[(start+(e.shiftKey ? -1 : 1)+list.length)%list.length]);
        return;
      }
      if (find) {
        e.preventDefault(); e.stopImmediatePropagation();
        if (closing) show(true);
        else if (search.hidden) startSearch();
        else close();
        return;
      }
      if (!plain) return;
      if (k === 'Escape') {
        e.preventDefault(); e.stopImmediatePropagation();
        if (!e.repeat) close();
        return;
      }
      if (closing) { e.preventDefault(); return; }
      const first = () => pages.querySelector('a[href]') || (!title.hidden ? title : closer);
      if(e.target===launchSearchButton)return;
      if (e.target === search) {
        if (['Enter','ArrowDown'].includes(k)) {
          e.preventDefault(); e.stopImmediatePropagation();
          if(k==='Enter')filter();
          centerFocus(k === 'Enter' ? first() : activeTab() || closer);
        }
        return;
      }
      if (k === '/' || k.length === 1 && k.trim()) {
        e.preventDefault(); e.stopImmediatePropagation();
        startSearch(k === '/' ? '' : k);
        return;
      }
      if (!['ArrowUp','ArrowDown','ArrowLeft','ArrowRight','Home','End','Enter',' '].includes(k)) return;
      clearIntent();
      const b = e.target.closest('[data-select]');
      if (k === 'Enter' || k === ' ') {
        if (b) { e.preventDefault(); choose(b); centerFocus(first()); }
        else if (k === ' ' && e.target.closest('a')) { e.preventDefault(); e.target.closest('a').click(); }
        return;
      }
      e.preventDefault(); e.stopImmediatePropagation();
      if (k === 'ArrowLeft') { centerFocus(activeTab()); return; }
      if (k === 'ArrowRight') { centerFocus(b ? title : first()); return; }
      const rows = b ? [...tabs.children] : [title,...pages.querySelectorAll('a[href]')].filter(el => !el.hidden);
      if (!rows.length) return;
      const start = rows.indexOf(document.activeElement);
      const index = k === 'Home' ? 0 : k === 'End' ? rows.length-1 :
        (Math.max(0,start)+(k === 'ArrowDown' ? 1 : -1)+rows.length)%rows.length;
      if (b) choose(rows[index]);
      centerFocus(rows[index]);
    },true);
    function clearMenu() {
      hide();
      rendered = active = null;
      visible = [];
      tabs.replaceChildren();
      pages.replaceChildren();
      title.replaceChildren();
      title.removeAttribute('href');
      title.removeAttribute('aria-label');
    }
    function forget(all=false) {
      clearMenu();
      purge(all);
      if (host[poolKey]?.owner === owner) delete host[poolKey];
    }
    function revoke() {
      if (blocked) return;
      blocked = true;
      trigger.disabled = true;
      forget(true);
    }
    window.addEventListener('apex:workspace-access-revoked',revoke);
    window.addEventListener('apex:quick-modules-cache-ended',revoke);
    window.addEventListener('storage',e => {
      if (!quick || blocked) return;
      if (e.key === quick.ownerKey && e.newValue !== quick.owner) return revoke();
      // Quick Modules handles the authorized refresh. A sibling can signal
      // the change while this menu is on screen. Retire the old links now.
      if (dialog.open && e.key === quick.key && e.newValue) {
        const revision = quick.read()?.validated_catalog_revision;
        if (revision && rendered?.catalog !== revision) clearMenu();
      }
    });
    window.addEventListener('apex:workspace-transition-start',() => { switching = true; forget(); });
    for (const event of ['apex:workspace-transition-failed','apex:workspace-transition-return']) {
      window.addEventListener(event,() => {
        switching = false;
        if (!blocked && !host[poolKey]) publish(bootstrap,mainSeed);
      });
    }
    window.addEventListener('apex:tab-activity',e => {
      if (!e.detail.active && dialog.open) hide();
      if (e.detail.active && rendered && rendered !== host[poolKey]) {
        // An inactive frame never republishes its older page bootstrap.
        clearMenu();
      }
    });
    window.addEventListener('pagehide',() => { if (dialog.open) hide(); });
    window.addEventListener('pageshow',e => {
      if (!e.persisted) return;
      // The tab host replaces restored documents. Standalone pages may only
      // navigate to the server's authorized overview until the next bootstrap.
      clearMenu();
      if (host === window) delete host[poolKey];
    });
    noMotion.addEventListener?.('change',() => {
      if (!noMotion.matches || !motion.length) return;
      if (closing) hide(true); else stopMotion();
    });
  }

  const hubSearch = document.getElementById('auroraHubSearch');
  if (hubSearch) {
    const cards = [...document.querySelectorAll('[data-aurora-submodule]')];
    const hubEmpty = document.getElementById('auroraHubEmpty');
    const hubCount = document.getElementById('auroraHubCount');
    const filterHub = () => {
      const terms = normalize(hubSearch.value).split(/\s+/).filter(Boolean);
      let matches = 0;
      cards.forEach(card => {card.hidden = !terms.every(word => normalize(card.dataset.search).includes(word)); if (!card.hidden) matches += 1;});
      if (hubEmpty) hubEmpty.hidden = matches !== 0;
      if (hubCount) hubCount.textContent = String(matches);
    };
    ApexEnter.bind(hubSearch,filterHub);
    document.querySelector('[data-aurora-clear-hub]')?.addEventListener('click', () => {hubSearch.value = ''; filterHub(); hubSearch.focus();});
  }
})();
