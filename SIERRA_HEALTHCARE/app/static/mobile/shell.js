/* Touch presentation of the existing authorized workspace. Navigation is delegated
   to the 0378 tab host, launcher, Quick Jump, settings and notification controls. */
(() => {
  'use strict';
  const root = document.documentElement;
  const mobile = () => ['phone','tablet'].includes(root.dataset.apexLayout);
  const $ = id => document.getElementById(id);
  const el = (tag,cls='',label='') => {
    const n=document.createElement(tag);
    n.className=cls; n.textContent=label;
    return n;
  };
  const paths={
    Home:'M3 10 12 3l9 7v10a1 1 0 0 1-1 1h-5v-8H9v8H4a1 1 0 0 1-1-1z',
    Search:'M18 10.5a7.5 7.5 0 1 1-15 0 7.5 7.5 0 1 1 15 0Zm-2 5.5 5 5',
    Modules:'M3 3h7v7H3z M14 3h7v7h-7z M3 14h7v7H3z M14 14h7v7h-7z',
    Tabs:'M6 3h14q1 0 1 1v14M3 7h14v14H3z M3 11h14',
    Profile:'M21.5 12a9.5 9.5 0 1 1-19 0 9.5 9.5 0 1 1 19 0ZM15 9.5a3 3 0 1 1-6 0 3 3 0 1 1 6 0ZM5.5 18.5q6.5-7 13 0',
    Down:'m6 9 6 6 6-6',Up:'m6 15 6-6 6 6',Right:'m9 6 6 6-6 6',Left:'m15 6-6 6 6 6',
    Go:'M5 19 19 5M7 5h12v12',Plus:'M4 12h16M12 4v16',Close:'M5 5l14 14M5 19 19 5',
    History:'M3 4v6h6M3 10a9 9 0 1 1 .5 6M12 7v5l3 2',Refresh:'M20 4v6h-6M20 10a8.5 8.5 0 1 0 0 5',
    Tasks:'M3 6l2 2 4-4M12 6h9M3 16l2 2 4-4M12 16h9',
    Order:'M8 4H5v17h14V4h-3M8 2h8v5H8zM9 12h6M9 16h4',
    Invoice:'M5 3l2 1.5L9 3l3 1.5L15 3l2 1.5L19 3v18l-2-1.5L15 21l-3-1.5L9 21l-2-1.5L5 21z M9 9h6M9 14h5',
    Stock:'M3 7l9-5 9 5v10l-9 5-9-5zM3 7l9 5 9-5M12 12v10',
    Delivery:'M2 18V5h12v13H9m5-10h4l4 5v5h-2m-6 0h2M2 18h3m4 0a2 2 0 1 1-4 0 2 2 0 0 1 4 0Zm11 0a2 2 0 1 1-4 0 2 2 0 0 1 4 0ZM14 13h8',
    MyRequests:'M3 5h18v16H3zM8 3v4m8-4v4M3 10h18m-12 5 2 2 4-4',
    Location:'M20 10c0 5-8 12-8 12S4 15 4 10a8 8 0 1 1 16 0ZM15 10a3 3 0 1 0-6 0 3 3 0 0 0 6 0Z',
    Factory:'M3 21V3h4l2 9 6-4v4l6-4v13zM7 17h1m3 0h1m3 0h1',
    Dark:'M20 14A9 9 0 1 1 10 3a8 8 0 0 0 10 11Z',
    Edit:'M4 16 16 4l4 4L8 20H4zm9-9 4 4M13 20h8',
    Switch:'M4 7h16l-4-4m4 14H4l4 4'
  };
  function icon(name){
    const svg=document.createElementNS('http://www.w3.org/2000/svg','svg'),p=document.createElementNS(svg.namespaceURI,'path');
    svg.setAttribute('class','am-icon');svg.setAttribute('viewBox','0 0 24 24');svg.setAttribute('aria-hidden','true');
    p.setAttribute('d',paths[name]||paths.Modules);svg.append(p);return svg;
  }
  function button(label,cls,fn,...children){
    const n=el('button',cls);n.type='button';n.setAttribute('aria-label',label);n.dataset.enterManaged='true';
    n.append(...children);n.addEventListener('click',fn);return n;
  }
  function listen(node,fn,options){
    if(!node)return;
    new MutationObserver(fn).observe(node,options || {attributes:true,childList:true,characterData:true,subtree:true});
  }
  function init(){
    const bar=$('apexAuroraBar'), trigger=$('auroraLauncherTrigger'), launcher=$('auroraLauncherDialog');
    if(!bar||!trigger||!launcher||$('apexMobileNav')) return;
    const profile=bar.querySelector('.profile-chip-link'), brand=bar.querySelector('.aurora-brand');
    const name=profile?.querySelector('strong')?.textContent || '';
    const role=profile?.querySelector('.profile-copy span')?.textContent || '';
    const workspace=$('workspaceProfileButton'), jump=$('apexQuickJump'), bell=$('notificationBell');
    const count=$('notificationBellCount'), task=$('apexTasksInbox'), home=$('apexHomeLauncher');
    const dock=$('apexQuickModulesDock'), shortcut=$('apexQuickModulesToggle'), cache=window.ApexQuickModulesCache;
    const metadata=cache?.metadata, ws=document.body.dataset.workspace;
    const valid=()=>!trigger.disabled&&window.ApexTabActivity?.active!==false&&window.ApexTabs?.active!==false;
    const nav=el('nav');nav.id='apexMobileNav';nav.setAttribute('aria-label','Mobile workspace');
    const sheet=el('dialog');sheet.id='apexMobileSheet';sheet.setAttribute('aria-labelledby','apexMobileSheetTitle');
    sheet.dataset.enterManaged='true';sheet.dataset.keyboardNavigation='native';sheet.setAttribute('closedby','any');
    const title=el('h2');title.id='apexMobileSheetTitle';
    const top=el('div','am-sheet-top'); top.append(title,button('Close','am-ic',()=>sheet.close(),icon('Close')));
    const body=el('div','am-sheet-body');
    sheet.append(top,body);document.body.append(nav,sheet);
    const tabsCount=$('apexTabsCount'), tabsRoot=$('apexWorkspaceTabs')?.shadowRoot;
    const profilePage=$('apexDevicePreferences');
    const tick=()=>mobile()&&valid();
    let focusReturn;
    function open(label,contents){
      focusReturn=document.activeElement;
      title.textContent=label;body.replaceChildren(contents);body.scrollTop=0;
      sheet.showModal();setActive();
    }
    function jumpTo(url,allowed=valid){
      if(!allowed())return;
      if(sheet.open)sheet.close();
      if(window.ApexJumpNavigate)void window.ApexJumpNavigate(url,allowed);
      else if(window.ApexWorkspaceSwitch?.hasUnsavedChanges?.()&&window.erpDiscard){
        window.erpDiscard().then(ok=>{if(ok&&allowed())location.assign(url)});
      }else location.assign(url);
    }
    function run(control){
      if(!control||control.disabled)return;
      if(sheet.open)sheet.close();
      control.click();
    }
    function shortcuts(){
      if(!shortcut || shortcut.disabled)return;
      if(sheet.open)sheet.close();
      if(shortcut.getAttribute('aria-expanded')!=='true')shortcut.click();
      $('apexQuickModulesSettings')?.focus({preventScroll:true});
    }
    const row=(title,sub,glyph,fn)=>{
      const t=el('span','am-flex');t.append(el('b','',title));
      if(sub)t.append(el('small','',sub));
      return button(title,'am-row',e=>{e.stopPropagation();fn()},icon(glyph),t,icon('Right'));
    };
    const accountActions=$('apexProfileActions');
    if(accountActions){
      if($('apexQuickAppearance'))accountActions.append(row('Appearance','Switch light or dark theme','Dark',()=>run($('apexQuickAppearance'))));
      if(shortcut)accountActions.append(row('Quick Modules','Choose and arrange shortcuts','Edit',shortcuts));
      if(workspace&&!workspace.disabled)accountActions.append(row('Switch workspace',workspace.textContent.trim(),'Switch',()=>run(workspace)));
      if(task)accountActions.append(row('Tasks','Open task inbox','Tasks',()=>run(task)));
      if(bell)accountActions.append(row('Notifications','Action Required','History',()=>run(bell)));
      accountActions.append(row('Sign out','','Go',()=>$('profileSessionHeading')?.scrollIntoView({block:'center'})));
    }
    function syncCount(){nav.querySelector('.am-tab-count').textContent=tabsCount?.textContent||''}
    function tabs(){
      const api=window.ApexTabs;
      if(!api||!tabsRoot)return;
      const container=el('div','am-tabs');
      function paint(){
        const current=Array.from(tabsRoot.querySelectorAll('.module-tab[data-id]'));
        const ids=current.map(node=>node.dataset.id);
        container.replaceChildren();
        current.forEach((node,i)=>{
          const id=ids[i], name=node.getAttribute('aria-label'), item=el('div','am-tab');
          const active=node.classList.contains('active');
          const choose=button('Open '+name,'am-tab-label',()=>{sheet.close();api.choose(id)},icon('Tabs'),el('span','am-flex',name));
          if(active)choose.setAttribute('aria-current','page');
          item.append(choose);
          for(const dir of [-1,1]){
            const move=button('Move '+name+(dir<0?' up':' down'),'am-ic',()=>{
              const ordered=ids.slice();ordered.splice(i,1);ordered.splice(i+dir,0,id);
              api.arrange(ordered);paint();
              container.children[i+dir]?.querySelector('button')?.focus();
            },icon(dir<0?'Up':'Down'));
            move.disabled=!ids[i+dir];item.append(move);
          }
          for(const action of ['Refresh','Close']){
            item.append(button(action+' '+name,'am-ic',()=>{sheet.close();if(action==='Refresh')api.reload(id);else api.close(id)},icon(action)));
          }
          container.append(item);
        });
        container.append(button('New tab','am-add-tab',()=>{sheet.close();api.add()},icon('Plus'),'New tab'));
      }
      paint();open('Tabs',container);
    }
    function openJump(e){
      e.stopPropagation();
      run(jump);
    }
    function menu(){
      if(!trigger.disabled)trigger.click();
    }
    for(const [label,fn] of [
      ['Home',()=>home?$('apexMainContent').scrollTo(0,0):jumpTo(brand.href)],
      ['Search',openJump],['Modules',menu],['Tabs',tabs],['Profile',()=>{if(valid())run(profile)}]
    ]){
      const tile=el('span','am-dock-icon');
      tile.append(icon(label));
      if(label==='Tabs')tile.append(el('span','am-tab-count'));
      const b=button(label,'am-key',fn,tile,el('span','',label));b.id='apexMobile'+label+'Button';
      if(label==='Tabs'&&!window.ApexTabs)b.disabled=true;
      if(label!=='Home'&&label!=='Profile')b.setAttribute('aria-haspopup','dialog');
      nav.append(b);
    }
    syncCount();
    listen(tabsCount,syncCount,{childList:true});
    function setActive(){
      const selected=sheet.open?title.textContent:launcher.open?'Modules':jump?.getAttribute('aria-expanded')==='true'?'Search':profilePage?'Profile':home?'Home':'';
      for(const b of nav.children){
        const label=b.getAttribute('aria-label');
        if(label==='Home'||label==='Profile'){
          if(label==='Profile'?profilePage:home)b.setAttribute('aria-current','page');
        }else b.setAttribute('aria-expanded',String(selected===label));
        b.classList.toggle('am-selected',selected===label);
      }
    }
    sheet.addEventListener('close',()=>{
      setActive();
      if(focusReturn?.isConnected&&document.activeElement===document.body)focusReturn.focus({preventScroll:true});
    });
    sheet.addEventListener('click',e=>{if(e.target===sheet)sheet.close()});
    listen(jump,setActive,{attributes:true,attributeFilter:['aria-expanded']});
    listen(launcher,setActive,{attributes:true,attributeFilter:['open']});
    $('jumpQuery')?.setAttribute('enterkeyhint','search');
    if(dock){
      const close=button('Close shortcuts','am-ic',()=>run(shortcut),icon('Close'));
      close.id='apexMobileCloseQuick';$('apexQuickModulesPanel')?.querySelector('header')?.append(close);
    }
    // Reuse the real module picker, including its guarded navigation, cached
    // authorization, focus management and reversible two-panel animation.
    const left=$('auroraModuleList'), pane=$('auroraModulePages');
    const drill=()=>mobile()&&window.innerWidth<360;
    const back=button('Main modules','am-ic',()=>{
      launcher.classList.remove('am-pages');
      left.querySelector('[aria-selected=true]')?.focus();
    },icon('Left'));
    back.id='apexMobileBack';pane.querySelector('.pane-top').prepend(back);
    const find=button('Find modules','am-ic',()=>{
      $('auroraLauncherSearch').dispatchEvent(new KeyboardEvent('keydown',{key:'k',ctrlKey:true,bubbles:true,cancelable:true}));
    },icon('Search'));
    find.id='apexMobileFind';$('auroraMenuTitle').append(find);
    const leave=button('Close modules','am-ic',()=>run($('auroraLauncherClose')),icon('Close'));
    leave.id='apexMobileLeave';$('auroraMenuTitle').append(leave);
    left.addEventListener('click',e=>{
      if(!drill()||!e.target.closest('[data-select]'))return;
      launcher.classList.add('am-pages');back.focus();
    });
    launcher.addEventListener('close',()=>launcher.classList.remove('am-pages'));
    launcher.addEventListener('cancel',e=>{
      if(!drill()||!launcher.classList.contains('am-pages'))return;
      e.preventDefault();e.stopImmediatePropagation();back.click();
    },true);
    window.addEventListener('keydown',e=>{
      if(!launcher.open||!launcher.contains(e.target))return;
      if(!mobile())return;
      if(drill() && launcher.classList.contains('am-pages') && ['ArrowLeft','Escape'].includes(e.key)){
        e.preventDefault();e.stopPropagation();back.click();return;
      }
      if(drill() && !launcher.classList.contains('am-pages') && ['Enter','ArrowRight'].includes(e.key)){
        const item=left.querySelector('[aria-selected=true]');
        if(item && (e.target===item || e.target.id==='auroraLauncherSearch')){
          e.preventDefault();e.stopPropagation();item.click();return;
        }
      }
      if(e.key!=='Tab')return;
      const keys=Array.from(launcher.querySelectorAll('button:not([disabled]),a[href],input'))
        .filter(k=>k.getClientRects().length && (!k.hasAttribute('data-select')||k.matches('[aria-selected=true]')));
      const i=keys.indexOf(document.activeElement);
      if(!keys.length)return;
      e.preventDefault();e.stopPropagation();
      keys[(i+(e.shiftKey?-1:1)+keys.length)%keys.length].focus();
    },true);


    // Home and Recent keep authorized destination keys only, never record
    // references, URLs with filters, business data or a second shortcut set.
    const area=el('section'), grid=el('div','am-grid'),recent=el('section','am-recent');
    const recentKey='mobile-recent.'+(metadata?.cache_scope||'');
    const session=window.ApexWorkspaceStorage?.session;
    let revoked=false;
    const catalog=()=>{
      const data=window.ApexQuickModulesCache?.metadata||metadata;
      if(revoked||!tick()||!data?.cache_scope||data.workspace!==ws||
        String(data.user_id)!==document.body.dataset.sidebarUser||data.cache_scope!==metadata?.cache_scope)return [];
      return (data.catalog||[]).filter(r=>r.key&&r.url?.startsWith('/')&&!/^\/[\\/]/.test(r.url)&&
        (ws==='life')===/^\/life(?:\/|$)/.test(r.url));
    };
    const recentKeys=()=>{
      try{
        const keys=JSON.parse(session?.getItem(recentKey)||'[]');
        return Array.isArray(keys)?keys.slice(0,10):[];
      }catch{return []}
    };
    function remember(){
      const item=catalog().find(r=>r.active&&!r.alias_for);
      if(!item||home)return;
      const keys=recentKeys();
      if(keys[0]===item.key)return;
      try{session?.setItem(recentKey,JSON.stringify([item.key,...keys.filter(k=>k!==item.key)].slice(0,10)))}catch{}
    }
    const standard=ws==='life'?['flow.production','flow.quality','flow.finished','flow.dispatch_requests','flow.shipping','inventory.list_inventory']:
      ['operations.order_tracking','invoices.list_invoices','inventory.list_inventory','delivery_requests.request_page','delivery_requests.operations_requests','locations.list_locations'];
    function glyph(item){
      const key=item.endpoint||item.key;
      for(const [re,symbol] of [[/invoice/,'Invoice'],[/order|operations/,'Order'],[/location/,'Location'],[/request_page|dispatch|delivery|shipping/,'Delivery'],
        [/production/,'Factory'],[/inventory|stock|finished/,'Stock'],[/task/,'Tasks'],[/booking|quality/,'MyRequests']])if(re.test(key))return symbol;
      return 'Modules';
    }
    function openItem(item){
      jumpTo(item.url,()=>catalog().some(r=>r.key===item.key&&item.url===r.url));
    }
    let lastHome;
    function paintHome(){
      if(!home||!tick())return;
      const all=catalog(), map=new Map(all.map(r=>[r.key,r]));
      let saved,hasPins=false;
      try{const state=window.ApexQuickModulesCache?.read();saved=state?.keys;hasPins=!!state?.preference_id}catch{}
      const links=new Map(Array.from($('apexQuickModulesList')?.querySelectorAll('a[data-quick-module-key]')||[],a=>[a.dataset.quickModuleKey,a]));
      const pins=Array.from(links.keys());
      const cards=(pins.length?pins:Array.isArray(saved)?saved:[]).map(k=>map.get(k)).filter(Boolean);
      if(!cards.length&&!hasPins){
        const available=all.filter(r=>!r.alias_for);
        for(const r of [...standard.map(key=>available.find(x=>x.endpoint===key)),...available]){
          if(r&&!cards.some(x=>x.url===r.url))cards.push(r);
          if(cards.length>=6)break;
        }
      }
      const items=recentKeys().map(key=>map.get(key)).filter(Boolean);
      const revision=JSON.stringify([cache?.metadata?.catalog_revision,pins,
        cards.map(item=>[item.key,item.name,item.url]),items.map(item=>[item.key,item.name,item.url])]);
      if(lastHome===revision)return;
      lastHome=revision;
      grid.replaceChildren();
      for(const item of cards){
        const tile=el('span','am-tile');
        const match=links.get(item.key);
        tile.append(match?.querySelector('.aqm-symbol svg')?.cloneNode(true)||icon(glyph(item)));
        const b=button(item.name,'am-card',()=>openItem(item),tile,el('span','',item.name));
        b.dataset.destination=item.key;
        grid.append(b);
      }
      if(!cards.length)grid.append(button('Explore modules','am-add-tab',menu,'Explore modules'));
      const list=limit=>{
        const group=el('div','am-list');
        for(const item of items.slice(0,limit))group.append(row(item.name,item.parent_name,glyph(item),()=>openItem(item)));
        return group;
      };
      recent.replaceChildren();
      if(items.length){
        const header=el('div','am-head');
        header.append(el('h2','','Recently opened'),button('Show recent destinations','am-ic',()=>open('Recently opened',list(10)),icon('History')));
        recent.append(header,list(2));
      }
    }
    if(home){
      area.id='apexMobileHome';area.setAttribute('aria-label','Home');
      const intro=el('div','am-intro'), who=el('div','am-flex');
      const account=el('h1');account.append(button('Open My Profile','am-profile-name',()=>run(profile),name));
      who.append(el('span','','Welcome back'),account);intro.append(who);
      if(role)intro.append(button('Open My Profile','am-role',()=>run(profile),role));
      area.append(intro);
      if(jump)area.append(button('Open Quick Jump','am-search',openJump,icon('Search'),el('span','am-flex',$('jumpQuery')?.placeholder||'Quick Jump'),icon('Go')));
      if(bell&&count){
        const action=row('Action Required','Review pending requests','Tasks',()=>run(bell));
        action.classList.add('am-actions');
        const update=()=>{
          const n=count.textContent.trim();
          action.hidden=count.hidden||!n||n==='0';
          const label=n+(n==='1'?' action required':' actions required');
          action.setAttribute('aria-label',label);action.querySelector('b').textContent=label;
        };
        listen(count,update);update();area.append(action);
      }
      const head=el('div','am-head');
      head.append(el('h2','','Quick Modules'));
      if(shortcut)head.append(button('Customize Quick Modules','am-ic',shortcuts,icon('Edit')));
      head.append(button('View all modules','am-view',menu,'View all',icon('Right')));
      area.append(head,grid,recent);
      const browse=button('Explore main modules and favorites','am-explore',()=>{
        home.classList.toggle('am-browse');
        browse.setAttribute('aria-expanded',String(home.classList.contains('am-browse')));
        if(home.classList.contains('am-browse'))browse.scrollIntoView({block:'start'});
      },icon('Modules'),'Main modules & favorites',icon('Down'));
      browse.setAttribute('aria-controls',home.id);browse.setAttribute('aria-expanded','false');
      area.append(browse);
      home.before(area);
      listen($('apexQuickModulesList'),paintHome,{childList:true});
    }
    function refresh(){
      root.classList.toggle('am-shell',mobile());
      if(!tick()){
        if(sheet.open)sheet.close();
        return;
      }
      setActive();syncCount();
      if(home)paintHome();else remember();
    }
    for(const event of ['apex:workspace-access-revoked','apex:quick-modules-cache-ended']){
      window.addEventListener(event,()=>{
        revoked=true;grid.replaceChildren();recent.replaceChildren();
        if(sheet.open)sheet.close();
        try{session?.removeItem(recentKey)}catch{}
      });
    }
    // Dialogs participate in platform Back natively. For the existing
    // non-modal panels, register a close request only while actually open.
    for(const [id,control] of [['apexJumpPopover',jump],['notificationPanel',bell],
      ['apexTaskPanel',task],['workspaceProfileMenu',workspace],['apexQuickModulesPanel',shortcut]]){
      const panel=$(id);
      if(!panel||!control)continue;
      let handler=null;
      const update=()=>{
        handler?.destroy();handler=null;
        if(!tick())return;
        if(panel.hidden){
          if(control===jump&&document.activeElement===document.body)$('apexMobileSearchButton').focus({preventScroll:true});
        }else if(window.CloseWatcher){
          try{
            handler=new window.CloseWatcher();
            handler.addEventListener('close',()=>{
              if(tick()&&!panel.hidden&&control.getAttribute('aria-expanded')==='true')control.click();
            },{once:true});
          }catch{}
        }
      };
      listen(panel,update,{attributes:true,attributeFilter:['hidden']});
      window.addEventListener('apex:layout',()=>{if(!panel.hidden)update()});
    }
    window.addEventListener('apex:tab-activity',refresh);
    window.addEventListener('apex:layout',refresh);
    refresh();
  }
  if(document.readyState==='loading')document.addEventListener('DOMContentLoaded',init,{once:true});
  else init();
})();
