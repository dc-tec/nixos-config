-- One in-memory reader per window. Documents never enter saved Rex options.
local home=os.getenv("HOME")
local path="/etc/profiles/per-user/"..home:match("[^/]+$").."/bin:/opt/homebrew/bin:/run/current-system/sw/bin:/usr/bin:/bin"
local width,cut,style=rex.text.width,rex.text.truncate,rex.tui.style
local palette={
  fg="#cad3f5",muted="#a5adcb",dim="#6e738d",title="#c6a0f6",head="#8aadf4",key="#8bd5ca",
  link="#91d7e3",val="#a6da95",num="#f5a97f",inline="#f5bde6",violet="#c6a0f6",bold="#f4dbd6",
  em="#cad3f5",math="#eed49f",diagram="#8bd5ca",red="#ed8796",
}
local ink,code,added,removed={},{},{},{}
for name,color in pairs(palette) do
  ink[name]=style{fg=color,bold=name=="title" or name=="head" or name=="bold" or name=="key"}
  code[name]=style{fg=color,bg="#1e2030"}
  added[name]=style{fg=color,bg="#283e39"}
  removed[name]=style{fg=color,bg="#472e3e"}
end
local selected=style{bg="#8aadf4",fg="#181926",bold=true}
local names={files="Documents",outline="Outline",refs="Verified by",links="Links",help="Keys"}
local help={
  "f     Choose a document · Tab switches to local drafts",
  "o     Jump to a heading",
  "l     Follow a local link · Esc returns to the previous page",
  "v     Show verifiedBy · Enter reads a file · a explores its Go package",
  "e     Edit the current passage in Neovim · :q returns",
  "s     Toggle source at this passage, including in a diff",
  "d     Toggle the rendered diff against HEAD",
  "b     Cycle HEAD, branch merge base and parent commit",
  "[ ]   Previous or next change",
  "/     Find text · n and p repeat the search",
  "j k   Scroll · Space and PageUp page · g and G jump",
  "← →   Pan a wide diagram or source line",
  "r     Reload now · saved files refresh automatically",
  "Esc   Back · q closes the reader",
}
local function request(ctx,action,extra)
  local c,o=ctx.cache,ctx.options
  local req=extra or {}
  req.action,req.root,req.session,req.window=action,o.root,o.session,o.window
  req.file=req.file or c.file
  local r=rex.exec({home.."/.config/rex/markdown-reader"},
    {env={PATH=path},timeout=14,stdin=rex.json.encode(req)})
  local ok,d=pcall(rex.json.decode,r and r.stdout or "")
  if not ok or not r.ok or not d then c.notice="Reader unavailable · r retry";return end
  if d.error then c.notice=d.error;return end
  return d
end

local function current(c)
  return c.doc and c.doc.rows[c.top] and c.doc.rows[c.top][1] or 1
end
local function near(rows,n)
  local best=1
  for i,r in ipairs(rows) do
    if #r[3]>0 and r[4]~="-" then
      if r[1]>=n then return i end
      best=i
    end
  end
  return best
end
local function jump(c,n)
  c.menu,c.pan,c.top=nil,0,near(c.doc.rows,n)
end
local function slug(s)
  return s:lower():gsub("[^%w%s_\128-\255%-]",""):gsub("%s+","-")
end
local function load(ctx,file,opts)
  local c=ctx.cache
  opts=opts or {}
  local line=opts.line or current(c)
  local res=request(ctx,"render",{file=file,width=c.w,source=opts.source or false,
    diff=opts.diff or false,base=opts.base or "head"})
  if not res then return false end
  c.doc,c.file,c.source,c.diff,c.base=res,file,opts.source,opts.diff,opts.base or "head"
  c.notice,c.query,c.finding,c.hits=nil,"",false,nil
  jump(c,line)
  if opts.anchor and opts.anchor~="" then
    c.notice="Heading unavailable · opened document"
    for _,h in ipairs(res.outline) do
      if slug(h[3])==opts.anchor:lower() then jump(c,h[1]);c.notice=nil;break end
    end
  elseif opts.first and res.hunks and #res.hunks>0 then c.top=res.hunks[1] end
  ctx:set_title(file:match("[^/]+$"))
  return true
end
local function refresh(ctx)
  local c=ctx.cache
  if c.file then load(ctx,c.file,{source=c.source,diff=c.diff,base=c.base}) end
end

local function watch(ctx)
  ctx:after(2.5,function()
    local c=ctx.cache
    if c.closed then return end
    if c.file and not c.menu and not c.finding and not c.loading then
      local meta=request(ctx,"stat")
      if not meta or meta.stamp~=c.doc.stamp then
        if meta then refresh(ctx) end
        ctx:redraw()
      end
    end
    watch(ctx)
  end)
end

local function filter(c)
  c.items,c.choice={},1
  for _,item in ipairs(c.all) do
    if c.filter=="" or item.text:lower():find(c.filter:lower(),1,true) then
      table.insert(c.items,item)
    end
  end
end
local function menu(ctx,kind)
  local c=ctx.cache
  c.menu,c.filter,c.all,c.finding=kind,"",{},false
  local function add(text,ref) table.insert(c.all,{text=text,ref=ref}) end
  if kind=="files" then
    local res=request(ctx,"list",{drafts=c.drafts})
    for _,file in ipairs(res and res.files or {}) do add(file,file) end
  elseif kind=="outline" then
    for _,h in ipairs(c.doc.outline) do add(string.rep("  ",math.max(0,h[4]-2))..h[3],h[1]) end
  elseif kind=="refs" then
    for _,ref in ipairs(c.doc.refs) do add(ref[2],ref[2]) end
  elseif kind=="links" then
    for _,link in ipairs(c.doc.links) do add(link[2].."  ·  "..link[3],link[3]) end
  else
    for _,line in ipairs(help) do add(line,line) end
  end
  filter(c)
end
local function location(c)
  return {file=c.file,line=current(c),source=c.source,diff=c.diff,base=c.base}
end
local function choose(ctx,item,explore)
  local c=ctx.cache
  if c.menu=="files" then
    if load(ctx,item.ref,{line=1}) then c.trail={} end
  elseif c.menu=="outline" then jump(c,item.ref)
  elseif c.menu=="refs" then
    request(ctx,explore and "explore" or "preview",{ref=item.ref})
  elseif c.menu=="links" then
    local target=request(ctx,"link",{href=item.ref})
    if not target then return end
    local prev=location(c)
    if load(ctx,target.file,{line=1,anchor=target.anchor}) then
      table.insert(c.trail,prev)
      if #c.trail>32 then table.remove(c.trail,1) end
    end
  else c.menu=nil end
end

local function close(ctx)
  local o=ctx.options
  ctx.cache.closed=true
  if o.session and o.return_block then
    rex.exec({"/usr/bin/env","rex","--autostart=false","focus","-s",o.session,o.return_block},
      {timeout=2,env={PATH=path}})
  end
  ctx:close()
end
local function edit(text,event)
  if event.key=="backspace" then return (text:gsub("[%z\1-\127\194-\244][\128-\191]*$","")) end
  if event.text and #text<120 then return text..event.text:gsub("%c","") end
  return text
end
local function seek(c,indices,next,include)
  if not indices or #indices==0 then c.notice="No matches";return end
  local pos=next and 1 or #indices
  for i=1,#indices do
    local idx=next and i or #indices-i+1
    local n=indices[idx]
    if (include and n==c.top) or (next and n>c.top) or (not next and n<c.top) then pos=idx;break end
  end
  c.top,c.pan=indices[pos],0
  c.notice=pos.." / "..#indices..(indices==c.hits and " matches · n/p" or " changes · [ ]")
end
local function search(c)
  c.hits={}
  for i,row in ipairs(c.doc.rows) do
    local line=""
    for _,run in ipairs(row[3]) do line=line..run[2] end
    if line:lower():find(c.query:lower(),1,true) then table.insert(c.hits,i) end
  end
  seek(c,c.hits,true,true)
end

local function key(ctx,event)
  local c,k=ctx.cache,event.key
  if c.loading then return end
  c.notice=nil
  if c.menu then
    local typing=c.menu=="files" or c.typing
    if k=="esc" then
      if c.filter~="" or c.typing then c.typing=false;c.filter="";filter(c)
      elseif c.doc then c.menu=nil
      else close(ctx);return end
    elseif k=="tab" and c.menu=="files" then c.drafts=not c.drafts;menu(ctx,"files")
    elseif k=="down" or (k=="j" and not typing) or k=="pagedown" then
      c.choice=math.max(1,math.min(#c.items,c.choice+(k=="pagedown" and c.page or 1)))
    elseif k=="up" or (k=="k" and not typing) or k=="pageup" then
      c.choice=math.max(1,c.choice-(k=="pageup" and c.page or 1))
    elseif k=="enter" or (k=="a" and c.menu=="refs" and not typing) then
      c.typing=false
      if c.items[c.choice] then choose(ctx,c.items[c.choice],k=="a") end
    elseif typing then c.filter=edit(c.filter,event);filter(c)
    elseif k=="/" then c.typing=true
    elseif k=="q" or k=="?" then c.menu=nil end
  elseif c.finding then
    if k=="esc" then c.finding=false
    elseif k=="enter" then
      c.finding=false
      if c.query~="" then search(c) end
    else c.query=edit(c.query,event) end
  elseif k=="q" then close(ctx);return
  elseif k=="esc" then
    if #c.trail>0 then
      local prev=c.trail[#c.trail]
      if load(ctx,prev.file,prev) then table.remove(c.trail) end
    else close(ctx);return end
  elseif k=="f" then menu(ctx,"files")
  elseif k=="o" then menu(ctx,"outline")
  elseif k=="l" then menu(ctx,"links")
  elseif k=="v" then menu(ctx,"refs")
  elseif k=="?" or k=="shift+/" then menu(ctx,"help")
  elseif k=="e" then request(ctx,"edit",{line=current(c)})
  elseif k=="r" then refresh(ctx)
  elseif k=="s" then load(ctx,c.file,{source=not c.source,diff=c.diff,base=c.base})
  elseif k=="d" then load(ctx,c.file,{source=c.source,diff=not c.diff,base=c.base,first=true})
  elseif k=="b" then
    local base=({head="branch",branch="parent",parent="head"})[c.base]
    if not load(ctx,c.file,{source=c.source,diff=true,base=base,first=true}) then
      if base=="branch" and load(ctx,c.file,{source=c.source,diff=true,base="parent",first=true}) then
        c.notice="Branch base unavailable · using HEAD^"
      elseif base=="parent" then load(ctx,c.file,{source=c.source,diff=true,base="head",first=true}) end
    end
  elseif c.diff and (k=="]" or k=="[") then seek(c,c.doc.hunks,k=="]")
  elseif k=="/" then c.query="";c.finding=true
  elseif k=="n" or k=="p" then seek(c,c.hits,k=="n")
  elseif k=="left" or k=="right" then
    c.pan=math.min(c.maxpan or 0,math.max(0,c.pan+(k=="right" and 12 or -12)))
  else
    local steps={down=1,up=-1,j=1,k=-1,space=c.page,pagedown=c.page,pageup=-c.page,g=-#c.doc.rows,G=#c.doc.rows,["shift+g"]=#c.doc.rows}
    c.top=math.max(1,math.min(#c.doc.rows,c.top+(steps[k] or 0)))
  end
  ctx:redraw()
end

local function draw(ctx,f)
  local c=ctx.cache
  local w,h=math.min(104,f.width-4),f.height
  if w<38 or h<10 then f:print(1,1,ink.num(cut("Markdown · enlarge pane",f.width)));return end
  local left=math.floor((f.width-w)/2)+1
  local function line(y,pen,text,x)
    x=x or 0
    if x<w then f:print(left+x,y,pen(cut(text,w-x))) end
  end
  c.page=h-6
  if not c.loading and w~=c.w and not c.menu then
    c.w=w
    if c.doc then
      c.loading=true
      ctx:after(.1,function() refresh(ctx);c.loading=false;ctx:redraw() end)
    end
  end
  if not c.doc then c.w=w end
  if c.loading or (not c.doc and not c.menu) then line(2,ink.muted,"Reading…");return end
  local d=c.doc
  local n=c.menu and c.choice or c.top
  local total=c.menu and #c.items or #d.rows
  local mode=c.menu and (c.menu=="files" and c.drafts and "Local drafts" or names[c.menu]) or
    (c.source or d.fallback) and "Source" or "Reading"
  if c.diff and not c.menu then mode=mode.." Δ "..d.base end
  local status=mode.."  "..(total==0 and 0 or n).."/"..total
  local name=c.menu=="files" and ctx.options.root or c.file
  local space=w-width(status)-6
  if width(name)>space then name=name:match("[^/]+$") or name end
  if space>3 then line(2,ink.key,"▤  "..cut(name,space)) end
  line(2,ink.muted,status,math.max(0,w-width(status)))
  line(3,ink.dim,string.rep("─",w))
  local foot
  if c.menu then
    local typing=c.menu=="files" or c.typing
    if typing then line(4,ink.head,"/ "..c.filter.."▏") end
    local first=math.max(1,math.min(n-math.floor(c.page/2),total-c.page+1))
    for i=first,math.min(total,first+c.page-1) do
      local item=c.items[i].text
      if width(item)>w-3 then item="…"..item:sub(#cut(item,width(item)-w+4)+1) end
      line(5+i-first,i==n and selected or ink.fg,(i==n and "› " or "  ")..item)
    end
    if total==0 then line(6,ink.muted,"No matching entries") end
    foot=c.menu=="files" and "Type to filter   ↑↓ select   Enter read   Tab "..(c.drafts and "documents" or "local drafts").."   Esc back"
      or c.menu=="refs" and "Enter preview   a architecture   / filter   Esc back"
      or "↑↓ select   Enter jump   / filter   Esc back"
  else
    c.maxpan=0
    for i=n,math.min(total,n+c.page-1) do
      local y,row=i-n+5,d.rows[i]
      local x=0
      if row[4] then
        line(y,row[4]=="+" and ink.val or ink.red,row[4]);x=2
      end
      local kind=row[2]
      if kind=="source" then
        line(y,ink.dim,row[4]=="-" and "    ·" or string.format("%5d",row[1]),x);x=x+7
      end
      local paint=row[4]=="+" and added or row[4]=="-" and removed or kind=="code" and code or ink
      if paint~=ink then line(y,paint.fg,string.rep(" ",w-x),x) end
      for _,run in ipairs(row[3]) do
        local text=run[2]
        if kind=="diagram" or kind=="source" then
          c.maxpan=math.max(c.maxpan,width(text)+x-w)
          text=text:sub(#cut(text,c.pan)+1)
        end
        line(y,paint[run[1]] or ink.fg,text,x);x=x+width(text)
      end
    end
    if total==0 then line(5,ink.muted,"Empty document") end
    foot=c.diff and ("b base   s source   [ ] change   d exit diff   "..#d.hunks.." changes   ? keys")
      or "f files  o outline  / find  s source  d diff  ? keys  l links  v refs  e edit"
    if not c.diff and width(foot)>w then foot="f files  o outline  / find  s source  d diff  e edit  ? keys" end
    if width(foot)>w then foot="/ find  s source  d diff  ? keys" end
    if c.maxpan>0 then foot="← → pan   "..foot end
    if c.finding then foot="/ "..c.query.."▏   Enter find" end
  end
  line(h-1,c.notice and ink.num or ink.muted,c.notice or foot)
end

rex.block_type{
  name="org.roel.markdown",title="Markdown",
  description="Read and compare local Markdown documents.",
  create=function(ctx)
    local c=ctx.cache
    c.trail,c.w,c.page,c.top,c.drafts,c.loading={},76,12,1,false,true
    ctx:set_title("Markdown")
    ctx:after(.03,function() menu(ctx,"files");c.loading=false;ctx:redraw();watch(ctx) end)
  end,
  draw=draw,key=key,
}
