-- Rex Server 1.1 Lua block. Keep desk data in the block cache, out of saved state.
local home = os.getenv("HOME")
local path = "/etc/profiles/per-user/" .. home:match("[^/]+$") ..
  "/bin:/opt/homebrew/bin:/run/current-system/sw/bin:/usr/bin:/bin"
local names = {"Projects", "Pulls", "Work", "Security", "Decisions", "Releases"}
local impact_names = {"Consumers", "Packages", "Symbols", "Code", "Tests", "Docs"}
local arch_names = {"Packages", "Links", "Decisions", "Code", "Tests", "History", "Findings"}
local hints = {
  "Declared pins compared with the local client",
  "Imports and changed client packages",
  "Client exports with edits or a call path to an edit",
  "Consumer references in production code",
  "References in test source · tests not run",
  "Documentation mentions · check for updates",
}
local function tabs(c) return c.arch and arch_names or c.impact and impact_names or names end
local style, width, truncate = rex.tui.style, rex.text.width, rex.text.truncate
local ink = {
  title = style{fg="#cad3f5",bold=true}, text = style{fg="#cad3f5"},
  muted = style{fg="#a5adcb"}, blue = style{fg="#8aadf4",bold=true},
  green = style{fg="#a6da95"}, amber = style{fg="#eed49f"}, red = style{fg="#ed8796"},
  lilac = style{fg="#c6a0f6",bold=true}, selected = style{fg="#181926",bg="#8aadf4",bold=true},
  rule = style{fg="#494d64"},
}

local function helper(request)
  return rex.exec({"/usr/bin/env","python3","-I","-B",home .. "/.config/rex/kubebao.py"},{
    env={PATH=path}, timeout=15, stdin=rex.json.encode(request)
  })
end

-- Keep the graph in memory. Load declarations, tests and Git history only
-- when the user asks for them, at most once per package per refresh.
local function arch_rows(c)
  local pages = c.data.pages
  local page = arch_names[c.page]
  if c.page==1 then return pages.Packages end
  local node = c.nodes[c.node]
  if not node then return {} end
  if c.page==2 then return node.links end
  if c.page>=4 and c.page<=6 and not c.details[c.node] then
    local res = helper({view="package",checkout=c.checkout,package=c.node,head=c.data.head})
    local ok, data = pcall(rex.json.decode,res and res.stdout or "")
    if not ok or not res.ok or not data then
      c.notice="Package unavailable or HEAD changed · r refresh"
      return {}
    end
    c.details[c.node]=data
  end
  local rows={}
  for _,row in ipairs(pages[page] or {}) do
    if row.packages[c.node] then table.insert(rows,row) end
  end
  for _,row in ipairs((c.details[c.node] or {})[page] or {}) do table.insert(rows,row) end
  return rows
end

local function refresh(ctx)
  local c = ctx.cache
  if c.loading then return end
  c.loading = true
  c.notice = nil
  ctx:redraw()
  ctx:after(0.06, function()
    local result = helper({checkout=ctx.options.checkout or "",directory=ctx.options.directory,
      view=c.arch and "architecture" or c.impact and "compare_client" or "review"})
    local ok, data = pcall(rex.json.decode, result and result.stdout or "")
    c.loading = false
    if ok and result.ok and data and data.pages then
      c.data = data
      c.index, c.offset, c.expanded,c.site = 1, 0, false, 1
      if c.arch then
        c.nodes,c.details,c.trail={},{},{}
        for _,node in ipairs(data.pages.Packages) do c.nodes[node.key]=node end
        if not c.nodes[c.node] then c.node=nil; c.page=1 end
        c.archrows=arch_rows(c)
      end
    else
      c.notice = "Refresh failed" .. (c.data and " · displaying previous data" or " · check checkout and helper") .. " · r retry"
    end
    ctx:redraw()
  end)
end

local function create(ctx,impact,arch)
  local c = ctx.cache
  c.impact,c.arch,c.checkout = impact,arch,ctx.options.checkout
  c.page, c.index, c.offset, c.filter,c.site = 1, 1, 0, "",1
  ctx:set_title(arch and "Architecture Explorer" or impact and "Client impact" or ctx.options.checkout and "Repository context" or "KubeBao overview")
  refresh(ctx)
end

local function rows(c)
  local result = {}
  if not c.data then return result end
  for _, r in ipairs(c.archrows or c.data.pages[tabs(c)[c.page]] or {}) do
    if (not c.scope or c.scope == r.repo) and
      (not c.package or c.page<3 or c.page>5 or c.package==r.package) and
      (c.filter == "" or (r.title.." "..r.repo.." "..r.badge.." "..r.detail.." "..
        table.concat(r.lines," ")):lower():find(c.filter:lower(),1,true)) then
      table.insert(result,r)
    end
  end
  return result
end

local function view_source(ctx,source)
  local opts=ctx.options
  local result=helper({view="source",checkout=opts.checkout,session=opts.session,window=opts.window,
    repo=source.repo,file=source.file,line=source.line,symbol=source.symbol})
  if not result or not result.ok then ctx.cache.notice="Source unavailable · r refresh" end
end

local function page(c,n,target)
  local next_page=((n-1) % #tabs(c))+1
  if c.arch then
    if not c.data or c.loading then return end
    if next_page==1 then
      c.trail={}
    elseif c.page==1 or target then
      local selected=rows(c)[c.index]
      if not selected then return end
      table.insert(c.trail,{node=c.node,page=c.page,index=c.index,filter=c.filter})
      if #c.trail>32 then table.remove(c.trail,1) end
      c.node=target or selected.key
    end
  end
  c.page, c.index, c.offset,c.site = next_page, 1, 0,1
  c.expanded, c.filter, c.search = false, "", false
  if c.arch then
    c.archrows=arch_rows(c)
    if c.page==1 then
      for i,node in ipairs(c.archrows) do if c.node==node.key then c.index=i end end
    end
  end
end

local function open(ctx,url)
  if type(url) ~= "string" then return end
  if not (url:match("^https://github%.com/kubebao/") or url:match("^http://127%.0%.0%.1:7341/")) then return end
  local result = rex.exec({"/usr/bin/env","rex","--autostart=false","open",url},{timeout=5,env={PATH=path}})
  if not result or not result.ok then ctx.cache.notice = "Could not open link · check Rex Remote Control" end
end

local function close_panel(ctx)
  -- Otherwise Rex can focus the last pane in the underlying split.
  local opts = ctx.options
  if opts.session and opts.return_block then
    rex.exec({"/usr/bin/env","rex","--autostart=false","focus","-s",opts.session,opts.return_block},
      {timeout=2,env={PATH=path}})
  end
  ctx:close()
end

local function key(ctx,event)
  local c, k = ctx.cache, event.key
  local list = rows(c)
  local r = list[c.index]
  local previous = c.index
  if c.data and not c.loading and not (c.notice or ""):find("Refresh failed",1,true) then c.notice = nil end
  if c.search then
    if k=="enter" or k=="esc" then
      c.search = false
      if k=="esc" then c.filter="" end
    elseif k=="backspace" then
      c.filter=c.filter:gsub("[%z\1-\127\194-\244][\128-\191]*$","")
    elseif event.text and #c.filter<80 then
      c.filter=c.filter..event.text:gsub("%c","")
    end
    c.index, c.offset,c.site = 1, 0,1
  elseif k=="esc" or k=="q" then
    if c.expanded then c.expanded=false; c.offset=0
    elseif c.filter~="" then c.filter=""; c.index=1
    elseif c.arch and c.trail and #c.trail>0 then
      local last=table.remove(c.trail)
      c.node,c.page,c.index,c.filter=last.node,last.page,last.index,last.filter
      c.offset,c.site=0,1
      c.archrows=arch_rows(c)
    elseif c.arch and c.page~=1 then page(c,1)
    elseif c.package then c.package=nil; page(c,2)
    elseif c.scope then c.scope=nil; page(c,1)
    elseif ctx.options.checkout then close_panel(ctx); return
    else page(c,1) end
  elseif k=="r" then refresh(ctx)
  elseif k=="/" then c.search=true; c.expanded=false
  elseif k=="right" or k=="tab" or k=="l" then page(c,c.page+1)
  elseif k=="left" or k=="shift+tab" or k=="h" then page(c,c.page-1)
  elseif k:match("^[1-7]$") and tonumber(k)<=#tabs(c) then page(c,tonumber(k))
  elseif k=="g" and r then open(ctx,r.url)
  elseif k=="d" and r then open(ctx,r.desk)
  elseif k=="a" and r and not c.arch and not c.impact and not c.checkout then
    local res=helper({view="explore",repo=r.repo})
    if not res or not res.ok then c.notice="Architecture unavailable · check the local checkout" end
  elseif (k=="n" or k=="p") and r and r.sites then
    c.site=(c.site-1+(k=="n" and 1 or -1)) % #r.sites+1
    c.offset=0
  elseif k=="v" and r and r.source then view_source(ctx,r.sites and r.sites[c.site] or r.source)
  elseif k=="space" and (c.impact or c.arch) and r then
    c.expanded=not c.expanded
    c.offset=0
  elseif k=="enter" and r then
    if c.arch and not c.expanded and (c.page==1 or r.target) then
      page(c,2,r.target)
    elseif c.impact and not c.expanded and c.page==1 and r.badge~="No pin" and r.badge~="Unknown" then
      c.scope, c.package = r.repo, nil
      page(c,2)
    elseif c.impact and not c.expanded and c.page==2 then
      c.scope,c.package=r.repo,r.package
      page(c,r.badge=="Same" and 4 or 3)
    elseif c.page==1 and not ctx.options.checkout and not c.expanded then
      c.scope=r.repo
      page(c,r.url and 2 or 1)
      if not r.url then c.expanded=true end
    else
      c.expanded=not c.expanded
      c.offset=0
    end
  elseif (k=="up" or k=="k" or k=="down" or k=="j") and r then
    local delta=(k=="down" or k=="j") and 1 or -1
    if c.expanded then c.offset=math.max(0,math.min(c.offset+delta,c.maxoffset or 0))
    else c.index=math.max(1,math.min(#list,c.index+delta)) end
  elseif k=="home" then c.index=1
  elseif k=="end" then c.index=math.max(1,#list) end
  if previous~=c.index then c.site=1 end
  ctx:redraw()
end

local function draw(ctx,f)
  local c=ctx.cache
  local w,h=f.width,f.height
  if w<38 or h<12 then f:print(1,1,ink.amber(truncate("KubeBao · enlarge pane",w)));return end
  local x=math.max(2,math.floor((w-176)/2))
  local right=w-x+1
  local span=right-x+1
  local function line(left,y,limit,color,s)
    if y>h or limit<1 then return end
    if width(s)>limit then s=truncate(s,limit-1).."…" end
    f:print(left,y,ink[color](s))
  end
  local scope=c.scope or (c.data and c.data.scope~="" and c.data.scope)
  local status=c.loading and "Loading…" or c.data and c.data.time or "Offline"
  local title="KUBEBAO  /  "..(scope or "Overview").."   ·   Read only"
  if c.arch then
    title="ARCHITECTURE" .. (c.data and "   "..scope.."   "..c.data.head:sub(1,10).."   ·   "..c.data.status or "")
  elseif c.impact then
    title="CLIENT IMPACT" .. (c.data and "   "..c.data.client or "") ..
      (scope and "  →  "..scope or "") .. (c.package and c.page>=3 and c.page<=5 and " / "..c.package or "") ..
      (span>106 and c.data and c.data.checkout~="" and "   ·   "..c.data.checkout or "").."   ·   Local"
  end
  line(x,2,span-width(status)-2,"lilac",title)
  line(right-width(status)+1,2,width(status),"muted",status)
  if not c.data then
    line(x,5,span,c.notice and "red" or "muted",c.notice or
      (c.arch and "Reading local Go packages and architecture records…" or
       c.impact and "Comparing local Go sources and dependency pins…" or "Reading local checkouts, GitHub and Review Desk…"))
    return
  end
  local pos=x
  for i,name in ipairs(tabs(c)) do
    local tab
    if span>=82 then tab=" "..i.." "..name.." "
    elseif span>=72 then tab=i.." "..name.." "
    else tab=" "..i..(i==c.page and " "..name or "").." " end
    line(pos,4,right-pos+1,c.page==i and "selected" or "muted",tab)
    pos=pos+width(tab)+1
  end
  local list=rows(c)
  local item=list[c.index]
  local foot=c.notice or (c.search and ("/ "..c.filter.."▏   Enter apply   Esc cancel"))
  if not foot then
    local links=(item and item.url and "   g GitHub" or "")..(item and item.desk and "   d Desk" or "")
    if item and item.source then links="   v source"..links end
    if item and not c.impact and not c.arch and not c.checkout then links=links.."   a architecture" end
    foot="↑↓ "..(c.expanded and "scroll" or "select").."   ←→ tabs   / filter   r refresh"..links..
      (ctx.options.checkout and not (c.scope or c.expanded or c.filter~="" or c.arch and c.page~=1) and "   Esc close" or "   Esc back")
  end
  line(x,h-1,span,c.notice and "amber" or "muted",foot)
  local count=#list==0 and "0" or c.index.." / "..#list
  local hint=c.filter~="" and ((c.arch and c.page~=1 and c.node.."   ·   " or "").."Filter  "..c.filter) or
    c.arch and (c.page==1 and "Go packages · select one to explore" or c.node) or
    c.impact and hints[c.page] or
    (c.page==2 and "Open PRs + one recent merge per repository" or
     c.page==3 and "Unfinished work" or c.page==4 and "Open and changed findings" or
     c.page==5 and "Decision guide and map freshness" or
     c.page==6 and "Published versions" or "Repositories")
  line(x,6,span,"muted",count.."   "..hint)
  if not item then
    local msg=c.filter~="" and "No matches" or "No records for this view"
    if c.arch and c.filter=="" then
      if c.page==2 then msg="No imports within this module for the selected package."
      elseif c.page==3 or c.page==7 then msg="No matching Review Desk records · "..c.data.status
      elseif c.page==5 then msg="No local test files in this package." end
    elseif not c.impact and c.filter=="" and scope and c.page>=3 and c.page<=5 then msg="No Review Desk records for "..scope end
    if c.impact and c.filter=="" and c.page==3 then msg="No export changes shown · check pin status on Consumers" end
    line(x,8,span,"muted",msg)
    return
  end
  local wide=span>=106
  local left=wide and math.floor(span*0.49) or span
  local top,bottom=8,h-3
  local detailX,detailY=x,top
  if not c.expanded then
    local last=wide and bottom or math.min(bottom,top+math.floor((bottom-top)*0.52))
    local slots=math.max(1,math.floor((last-top+2)/3))
    local first=math.max(1,math.min(c.index-math.floor(slots/2),#list-slots+1))
    for i=first,math.min(first+slots-1,#list) do
      local r,y=list[i],top+(i-first)*3
      local bw=width(r.badge)
      local selected=i==c.index
      line(x,y,2,selected and "blue" or "rule",selected and "▸" or "·")
      line(x+2,y,left-bw-4,selected and "selected" or "title",r.title)
      line(x+left-bw,y,bw,r.tone,r.badge)
      local show_repo=not c.arch and (c.impact and c.page>1 and not c.scope or not c.impact and (c.page==2 or c.page==6))
      line(x+2,y+1,left-2,"muted",(show_repo and r.repo.."   " or "")..r.detail)
    end
    if wide then
      for y=top,bottom do line(x+left+1,y,1,"rule","│") end
      detailX=x+left+4
    else detailY=last+2 end
  end
  local dw=right-detailX+1
  local content={}
  local function add(color,s)
    for _,v in ipairs(rex.text.wrap(s,dw)) do table.insert(content,{color,v}) end
    table.insert(content,{"text",""})
  end
  add(item.tone,item.repo.."   /   "..item.badge)
  if c.page~=1 or c.arch then add("title",item.title) end
  if c.arch and item.sites then add("muted",item.detail) end
  if item.sites then add("blue",item.sites[c.site].label)
  elseif item.detail~=item.lines[1] then add("muted",item.detail) end
  for _,v in ipairs(item.lines) do add("text",v) end
  local height=math.max(0,bottom-detailY+1)
  c.maxoffset=math.max(0,#content-height)
  local offset=c.expanded and math.min(c.maxoffset,c.offset) or 0
  for i=1,height do
    local v=content[i+offset]
    if v then line(detailX,detailY+i-1,dw,v[1],v[2]) end
  end
  local action=c.expanded and "Enter  back" or c.page==1 and not ctx.options.checkout and "Enter  focus repository" or "Enter  details"
  if c.impact and not c.expanded then
    if c.page==1 and item.badge~="No pin" and item.badge~="Unknown" then action="Enter  inspect consumer"
    elseif c.page==2 then action="Enter  inspect package" end
  end
  if c.impact and not c.expanded and c.page<=2 then action=action.."   Space  details" end
  if c.arch and not c.expanded then
    if c.page==1 then action="Enter  explore links   Space  details"
    elseif item.target then action="Enter  follow package   Space  details" end
  end
  if item.sites then action=action.."   n/p  location "..c.site.."/"..#item.sites end
  line(x,h-2,span,"blue",action..(c.maxoffset>offset and "   ·   more below" or ""))
end

rex.block_type{
  name="org.kubebao.review",
  title="KubeBao Review",
  description="Read-only GitHub and Review Desk context.",
  create=function(ctx) create(ctx,false) end, draw=draw, key=key,
}

rex.block_type{
  name="org.kubebao.impact",
  title="KubeBao Client Impact",
  description="Read-only comparison of local client source and consumer pins.",
  create=function(ctx) create(ctx,true) end, draw=draw, key=key,
}

rex.block_type{
  name="org.kubebao.architecture",
  title="KubeBao Architecture Explorer",
  description="Local Go package links, decisions, tests and history.",
  create=function(ctx) create(ctx,false,true) end, draw=draw, key=key,
}
