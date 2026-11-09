/* Isolate legacy URLs too. Backend installation and action gates remain authoritative. */
(() => {
  const central=/^\/(life\/|static\/|assets\/|_assets\/|login(?:\/|$)|logout(?:\/|$)|forgot-password|change-password|admin\/|profile(?:\/|$)|email-connections\/|workspaces\/switch\/|sierra-healthcare\/|sierra-life\/)/;
  const scoped=value=>{const u=new URL(value,location.href);const businessAdmin=/^\/admin\/(?:$|activity\.xlsx$|stock-activity(?:[/.]|$))/.test(u.pathname);if(u.origin===location.origin && (businessAdmin || !central.test(u.pathname)) && u.searchParams.get('workspace')!=='healthcare')u.pathname='/life'+u.pathname;return u.href;};
  const original=window.fetch;
  window.fetch=function(input,options){if(input instanceof Request)return original.call(this,new Request(scoped(input.url),input),options);return original.call(this,scoped(input),options);};
  const open=XMLHttpRequest.prototype.open;
  XMLHttpRequest.prototype.open=function(method,url,...args){return open.call(this,method,scoped(url),...args);};
  document.addEventListener('click',e=>{const a=e.target.closest('a[href]');if(a)a.href=scoped(a.href);},true);
  document.addEventListener('submit',e=>{e.target.action=scoped(e.target.action||location.href);},true);
})();
