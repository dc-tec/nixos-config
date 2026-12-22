-- Rex Server 1.1 Lua block. Keep desk data in the block cache, out of saved state.
local home = os.getenv("HOME")
local path = "/etc/profiles/per-user/" .. home:match("[^/]+$") ..
  "/bin:/opt/homebrew/bin:/run/current-system/sw/bin:/usr/bin:/bin"
local names = {"Projects", "Pulls", "Work", "Security", "Decisions", "Releases"}
local style, width, truncate = rex.tui.style, rex.text.width, rex.text.truncate
local ink = {
  title = style{fg="#cad3f5",bold=true}, text = style{fg="#cad3f5"},
  muted = style{fg="#a5adcb"}, blue = style{fg="#8aadf4",bold=true},
  green = style{fg="#a6da95"}, amber = style{fg="#eed49f"}, red = style{fg="#ed8796"},
  lilac = style{fg="#c6a0f6",bold=true}, selected = style{fg="#181926",bg="#8aadf4",bold=true},
  rule = style{fg="#494d64"},
}

local function refresh(ctx)
  local c = ctx.cache
  if c.loading then return end
  c.loading = true
  c.notice = nil
  ctx:redraw()
  ctx:after(0.06, function()
    local result = rex.exec({"/usr/bin/env","python3","-I","-B",home .. "/.config/rex/kubebao.py"},{
      env={PATH=path}, timeout=15, stdin=rex.json.encode({checkout=ctx.options.checkout or ""})
    })
    local ok, data = pcall(rex.json.decode, result and result.stdout or "")
    c.loading = false
    if ok and result.ok and data and data.pages then
      c.data = data
      c.index, c.offset, c.expanded = 1, 0, false
    else
      c.notice = "Refresh failed" .. (c.data and " · displaying previous data" or " · check checkout and helper") .. " · r retry"
    end
    ctx:redraw()
  end)
end

local function create(ctx)
  local c = ctx.cache
  c.page, c.index, c.offset, c.filter = 1, 1, 0, ""
  ctx:set_title(ctx.options.checkout and "Repository context" or "KubeBao overview")
  refresh(ctx)
end

local function rows(c)
  local result = {}
  if not c.data then return result end
  for _, r in ipairs(c.data.pages[names[c.page]] or {}) do
    if (not c.scope or c.scope == r.repo) and
      (c.filter == "" or (r.title.." "..r.repo.." "..r.badge.." "..r.detail.." "..
        table.concat(r.lines," ")):lower():find(c.filter:lower(),1,true)) then
      table.insert(result,r)
    end
  end
  return result
end

local function page(c,n)
  c.page, c.index, c.offset = ((n-1) % #names)+1, 1, 0
  c.expanded, c.filter, c.search = false, "", false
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
    c.index, c.offset = 1, 0
  elseif k=="esc" or k=="q" then
    if c.expanded then c.expanded=false; c.offset=0
    elseif c.filter~="" then c.filter=""; c.index=1
    elseif c.scope then c.scope=nil; page(c,1)
    elseif ctx.options.checkout then close_panel(ctx); return
    else page(c,1) end
  elseif k=="r" then refresh(ctx)
  elseif k=="/" then c.search=true; c.expanded=false
  elseif k=="right" or k=="tab" or k=="l" then page(c,c.page+1)
  elseif k=="left" or k=="shift+tab" or k=="h" then page(c,c.page-1)
  elseif k:match("^[1-6]$") then page(c,tonumber(k))
  elseif k=="g" and r then open(ctx,r.url)
  elseif k=="d" and r then open(ctx,r.desk)
  elseif k=="enter" and r then
    if c.page==1 and not ctx.options.checkout and not c.expanded then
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
  line(x,2,span-width(status)-2,"lilac","KUBEBAO  /  "..(scope or "Overview").."   ·   Read only")
  line(right-width(status)+1,2,width(status),"muted",status)
  if not c.data then
    line(x,5,span,c.notice and "red" or "muted",c.notice or "Reading local checkouts, GitHub and Review Desk…")
    return
  end
  local pos=x
  for i,name in ipairs(names) do
    local tab=span>=76 and " "..i.." "..name.." " or " "..i..(i==c.page and " "..name or "").." "
    line(pos,4,right-pos+1,c.page==i and "selected" or "muted",tab)
    pos=pos+width(tab)+1
  end
  local list=rows(c)
  local item=list[c.index]
  local foot=c.notice or (c.search and ("/ "..c.filter.."▏   Enter apply   Esc cancel"))
  if not foot then
    local links=(item and item.url and "   g GitHub" or "")..(item and item.desk and "   d Desk" or "")
    foot="↑↓ "..(c.expanded and "scroll" or "select").."   ←→ tabs   / filter   r refresh"..links..
      (ctx.options.checkout and "   Esc close" or "   Esc back")
  end
  line(x,h-1,span,c.notice and "amber" or "muted",foot)
  local count=#list==0 and "0" or c.index.." / "..#list
  local hint=c.filter~="" and "Filter  "..c.filter or
    (c.page==2 and "Open PRs + one recent merge per repository" or
     c.page==3 and "Unfinished work" or c.page==4 and "Open and changed findings" or
     c.page==5 and "Decision guide and map freshness" or
     c.page==6 and "Published versions" or "Repositories")
  line(x,6,span,"muted",count.."   "..hint)
  if not item then
    local msg=c.filter~="" and "No matches" or "No records for this view"
    if c.filter=="" and scope and c.page>=3 and c.page<=5 then msg="No Review Desk records for "..scope end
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
      line(x+2,y+1,left-2,"muted",((c.page==2 or c.page==6) and r.repo.."   " or "")..r.detail)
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
  if c.page~=1 then add("title",item.title) end
  if item.detail~=item.lines[1] then add("muted",item.detail) end
  for _,v in ipairs(item.lines) do add("text",v) end
  local height=math.max(0,bottom-detailY+1)
  c.maxoffset=math.max(0,#content-height)
  local offset=c.expanded and math.min(c.maxoffset,c.offset) or 0
  for i=1,height do
    local v=content[i+offset]
    if v then line(detailX,detailY+i-1,dw,v[1],v[2]) end
  end
  local action=c.expanded and "Enter  back" or c.page==1 and not ctx.options.checkout and "Enter  focus repository" or "Enter  details"
  line(x,h-2,span,"blue",action..(c.maxoffset>offset and "   ·   more below" or ""))
end

rex.block_type{
  name="org.kubebao.review",
  title="KubeBao Review",
  description="Read-only GitHub and Review Desk context.",
  create=create, draw=draw, key=key,
}
