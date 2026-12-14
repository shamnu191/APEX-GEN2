/* Scope legacy relative business URLs to this mounted Life component. */
(() => {
  const central=/^\/(?:auth\/(?:authorize|signout)(?:[/?]|$)|sierra-healthcare(?:[/?]|$)|my-profile(?:[/?]|$)|forgot-password(?:[/?]|$))/;
  const scoped=value=>{const u=new URL(value,location.href);if(u.origin===location.origin && !/^\/life(?:\/|$)/.test(u.pathname) && !central.test(u.pathname))u.pathname='/life'+u.pathname;return u.href;};
  window.ApexWorkspaceURL=scoped;
  const original=window.fetch;
  window.fetch=function(input,options){if(input instanceof Request)return original.call(this,new Request(scoped(input.url),input),options);return original.call(this,scoped(input),options);};
  const open=XMLHttpRequest.prototype.open;
  XMLHttpRequest.prototype.open=function(method,url,...args){return open.call(this,method,scoped(url),...args);};
  document.addEventListener('click',e=>{const a=e.target.closest('a[href]');if(a && !a.getAttribute('href').startsWith('#') && !a.hasAttribute('data-central-workspace'))a.href=scoped(a.href);},true);
  document.addEventListener('submit',event=>{
    const form=event.target;
    if(!(form instanceof HTMLFormElement))return;
    // A control named "action" shadows HTMLFormElement.action on many Life forms.
    const target=Element.prototype.getAttribute.call(form,'action') || location.href;
    Element.prototype.setAttribute.call(form,'action',scoped(target));
  },true);
})();
