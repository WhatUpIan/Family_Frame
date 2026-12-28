sub init()
    m.top.backgroundUri = ""
    m.top.backgroundColor = "0x101C24FF"
    m.top.setFocus(true)
    m.config = ParseJson(ReadAsciiFile("pkg:/config.json"))
    m.usePairing = m.config.doesExist("pairing")
    m.cache = []
    m.photos = []
    m.index = 0
    m.paused = false
    m.busy = false
    m.polling = false
    m.current = ""
    m.currentKey = ""
    m.picture = m.top.findNode("picture")
    m.details = m.top.findNode("details")
    m.notice = m.top.findNode("notice")
    m.slide = m.top.findNode("slide")
    m.fade = m.top.findNode("fade")
    m.delay = m.top.findNode("fadeDelay")
    m.delay.observeField("fire", "fadeDetails")
    hintTimer = m.top.findNode("hintDelay")
    hintTimer.observeField("fire", "hideHint")
    m.hintTimer = hintTimer
    m.menu = m.top.findNode("menu")
    initOptions()
    m.slide.observeField("fire", "advance")
    m.feed = m.top.findNode("feedTask")
    m.image = m.top.findNode("imageTask")
    m.pair = m.top.findNode("pairTask")
    m.pair.observeField("result","pairReady")
    m.feed.observeField("result", "feedReady")
    m.image.observeField("result", "imageReady")
    timer = m.top.findNode("refresh")
    timer.observeField("fire", "refresh")
    m.refreshTimer = timer
    m.linking = false
end sub

' Read the existing registry in place so the previous package also keeps working.
function matchesPairingServer(savedServer as string, currentServer as string) as boolean
    if savedServer = currentServer then return true
    if currentServer <> "https://framelee.com/manage" then return false
    return savedServer = "https://perceptive-courage-production-fc507ba8.up.railway.app/manage"
end function

sub launchGallery()
    if m.usePairing
        m.link = CreateObject("roRegistrySection","FamilyFramePair23")
        if matchesPairingServer(m.link.read("server"), m.config.url)
            m.config.token = m.link.read("token")
            m.config.number = m.link.read("number")
        end if
        if m.config.token = ""
            beginPair()
            return
        end if
    end if
    startGallery()
end sub

sub beginPair()
    if m.linking then return
    m.linking = true
    m.refreshTimer.control = "stop"
    m.slide.control = "stop"
    m.menu.visible = false
    hideHint()
    clearGallery()
    if m.top.saverMode then return
    m.top.findNode("pairPanel").visible = true
    m.pair.baseUrl = m.config.url
    m.pair.control = "run"
end sub

sub pairReady()
    result = m.pair.result
    if result.token <> invalid
        m.config.token = result.token
        m.config.number = result.number
        m.link.write("server",m.config.url)
        m.link.write("token",result.token)
        m.link.write("number",result.number)
        m.link.flush()
        m.linking = false
        m.paused = false
        m.top.findNode("pairPanel").visible = false
        m.top.findNode("qr").uri = ""
        startGallery()
    else if result.code <> invalid
        m.top.findNode("qr").uri = result.uri
        m.top.findNode("pairCode").text = Left(result.code,4) + "  " + Right(result.code,4)
        m.top.findNode("pairPage").text = "Or enter the code at " + result.page
    else
        m.top.findNode("pairCode").text = "Reconnecting…"
        m.top.findNode("qr").uri = ""
    end if
end sub

sub startGallery()
    if not m.top.saverMode
        m.top.findNode("hint").visible = true
        m.hintTimer.control = "start"
    end if
    m.feed.config = m.config
    m.image.config = m.config
    m.refreshTimer.control = "start"
    refresh()
end sub

sub configureSaver()
    if not m.top.saverMode then return
    hideHint()
    m.notice.visible = false
    m.top.findNode("empty").visible = false
    m.top.backgroundColor = "0x000000FF"
end sub

sub initOptions()
    m.titles = ["Layout","Frame","Surround","Captions","Slide time"]
    m.choices = [
        ["Smart fit","Whole photo","Fill and crop","Pair portraits"],
        ["Edge to edge","Gallery white","Natural oak","Black walnut","Classic gold","Instant print","Holiday"],
        ["Soft blur","Warm linen","Black"],
        ["Fade after 4s","Always on","Off"],
        ["10 seconds","15 seconds","30 seconds","60 seconds"]
    ]
    m.layouts = ["smart","fit","fill","pair"]
    m.frames = ["none","white","oak","walnut","gold","instant","holiday"]
    m.backgrounds = ["blur","linen","black"]
    m.seconds = [10,15,30,60]
    m.registry = CreateObject("roRegistrySection","FamilyFrame21")
    m.prefs = []
    m.values = []
    rows = m.top.findNode("rows")
    for i = 0 to 4
        v = 0
        if m.registry <> invalid then v = Int(Val(m.registry.read("option" + i.toStr())))
        if v < 0 or v >= m.choices[i].count() then v = 0
        m.prefs.push(v)
        title = rows.createChild("Label")
        title.translation = [32,143+i*62]
        title.width = 160
        title.height = 55
        title.font = "font:SmallSystemFont"
        title.text = m.titles[i]
        valueLabel = rows.createChild("Label")
        valueLabel.translation = [186,143+i*62]
        valueLabel.width = 330
        valueLabel.height = 55
        valueLabel.horizAlign = "right"
        valueLabel.font = "font:SmallBoldSystemFont"
        m.values.push(valueLabel)
    end for
    m.cursor = 0
end sub

sub hideHint()
    m.top.findNode("hint").visible = false
end sub

sub paintOptions()
    m.top.findNode("focusBar").translation = [16,143+62*m.cursor]
    for i = 0 to 4
        optionText = m.choices[i][m.edit[i]]
        if i = m.cursor then optionText = "<  " + optionText + "  >"
        m.values[i].text = optionText
    end for
    m.top.findNode("counter").text = "Family Frame 2.5    /    " + m.photos.count().toStr() + " slides"
end sub

sub openOptions()
    hideHint()
    m.edit = []
    for each v in m.prefs
        m.edit.push(v)
    end for
    m.menu.visible = true
    m.details.visible = false
    paintOptions()
end sub

sub closeOptions(save as boolean)
    oldList = feedPath()
    if save
        m.prefs = m.edit
        for i = 0 to 4
            if m.registry <> invalid then m.registry.write("option" + i.toStr(), m.prefs[i].toStr())
        end for
        if m.registry <> invalid then m.registry.flush()
    end if
    m.menu.visible = false
    if oldList <> feedPath()
        clearGallery()
        m.top.findNode("status").text = "Updating layout…"
        refresh()
    else
        showPhoto()
    end if
end sub

function feedPath() as string
    if m.prefs[0] = 3 then return "/slides?pair=true"
    return "/slides"
end function

sub refresh()
    if m.linking or m.polling then return
    m.polling = true
    m.feed.requestPath = feedPath()
    m.feed.control = "run"
end sub

sub feedReady()
    m.polling = false
    result = m.feed.result
    if result.denied
        clearGallery()
        if m.usePairing
            m.link.delete("token")
            m.link.flush()
            beginPair()
            return
        end if
        m.notice.text = ""
        m.top.findNode("status").text = "TV access ended. Download a new TV package."
        return
    end if
    if result.route <> feedPath()
        refresh()
        return
    end if
    if not result.ok
        m.notice.text = "Connection lost   •   Retrying"
        m.top.findNode("status").text = "Check the server and TV connection."
        return
    end if
    if result.style <> invalid and not m.menu.visible
        if result.style.revision <> m.registry.read("revision")
            m.prefs = result.style.options
            for i = 0 to 4
                m.registry.write("option" + i.toStr(), m.prefs[i].toStr())
            end for
            m.registry.write("revision",result.style.revision)
            m.registry.flush()
            if result.route <> feedPath()
                clearGallery()
                refresh()
                return
            end if
            resetClock()
            reveal(false)
        end if
    end if
    showState()
    incoming = result.photos
    if incoming.count() = 0
        clearGallery()
        m.top.findNode("status").text = "Text a photo to " + m.config.number + " to begin."
        return
    end if
    same = (incoming.count() = m.photos.count())
    if same
        for i = 0 to incoming.count()-1
            if incoming[i].id <> m.photos[i].id then same = false
        end for
    end if
    if same
        if m.currentKey <> slideKey() and not m.busy then showPhoto()
        return
    end if
    m.index = 0
    stillHere = false
    for i = 0 to incoming.count()-1
        if incoming[i].id = m.current
            stillHere = true
            if m.paused then m.index = i
        end if
    end for
    if not stillHere then clearGallery()
    m.photos = incoming
    showPhoto()
end sub

function slideKey() as string
    prefix = ""
    if m.top.saverMode then prefix = "saver_"
    return prefix + m.photos[m.index].id + "_" + m.prefs[0].toStr() + m.prefs[1].toStr() + m.prefs[2].toStr()
end function

sub resetClock()
    m.slide.control = "stop"
    m.slide.duration = m.seconds[m.prefs[4]]
    m.slide.control = "start"
end sub

sub showPhoto()
    if m.photos.count() = 0 then return
    resetClock()
    id = slideKey()
    if id = m.currentKey
        display(m.picture.uri)
    else if not m.busy
        for each cached in m.cache
            if cached = id
                display("tmp:/" + cached + ".jpg")
                return
            end if
        end for
        m.busy = true
        m.image.photoId = id
        route = "/slide/" + m.photos[m.index].id + "?layout=" + m.layouts[m.prefs[0]]
        m.image.requestPath = route + "&frame=" + m.frames[m.prefs[1]] + "&bg=" + m.backgrounds[m.prefs[2]]
        m.image.control = "run"
    end if
end sub

sub imageReady()
    m.busy = false
    result = m.image.result
    if result.denied then clearGallery()
    if m.photos.count() = 0
        if result.ok then DeleteFile(result.path)
        return
    end if
    if result.id <> slideKey()
        if result.ok then DeleteFile(result.path)
        showPhoto()
    else if result.ok
        m.cache.push(result.id)
        display(result.path)
        if m.cache.count() > 8
            oldest = m.cache.shift()
            DeleteFile("tmp:/" + oldest + ".jpg")
        end if
    else
        m.notice.text = "Photo unavailable   •   Retrying"
    end if
end sub

sub display(path as string)
    item = m.photos[m.index]
    m.current = item.id
    m.currentKey = slideKey()
    m.picture.uri = path
    m.top.findNode("empty").visible = false
    senderLabel = m.top.findNode("name")
    caption = m.top.findNode("caption")
    plate = m.top.findNode("plate")
    senderLabel.text = item.sender
    caption.text = item.caption
    caption.visible = (item.caption <> "")
    w = 36 + 15*Len(item.sender)
    h = 42
    if caption.visible
        h = 72
        cw = 36 + 14*Len(item.caption)
        if cw > w then w = cw
        if Len(item.caption) > 42 then h = 101
    end if
    if w < 116 then w = 116
    if w > 960 then w = 960
    plate.width = w
    plate.height = h
    senderLabel.width = w-32
    caption.width = w-32
    m.details.translation = [60,668-Int(h*0.80)]
    showState()
    reveal(false)
    resetClock()
end sub

sub showState()
    m.notice.text = ""
    if m.paused then m.notice.text = "Paused"
end sub

sub reveal(forceShow as boolean)
    m.delay.control = "stop"
    m.fade.control = "stop"
    m.details.opacity = 1
    m.details.visible = (forceShow or m.prefs[3] <> 2) and not m.menu.visible and m.current <> ""
    if m.top.saverMode or m.prefs[3] <> 1 then m.delay.control = "start"
end sub

sub fadeDetails()
    m.fade.control = "start"
end sub

sub advance()
    if not m.paused and not m.busy and not m.menu.visible and m.photos.count() > 1 then moveBy(1)
end sub

sub moveBy(delta as integer)
    n = m.photos.count()
    if n = 0 then return
    m.index = (m.index + delta + n) mod n
    showPhoto()
end sub

function onKeyEvent(key as string, press as boolean) as boolean
    if m.linking or m.top.saverMode or not press then return false
    if m.menu.visible
        if key = "up" or key = "down"
            stepBy = 1
            if key = "up" then stepBy = 4
            m.cursor = (m.cursor + stepBy) mod 5
        else if key = "right" or key = "left"
            n = m.choices[m.cursor].count()
            stepBy = 1
            if key = "left" then stepBy = n-1
            m.edit[m.cursor] = (m.edit[m.cursor] + stepBy) mod n
        else if key = "OK" or key = "back"
            closeOptions(key = "OK")
            return true
        end if
        paintOptions()
    else if key = "up" or key = "options"
        openOptions()
    else if key = "right"
        moveBy(1)
    else if key = "left"
        moveBy(-1)
    else if key = "play" or key = "OK"
        m.paused = not m.paused
        showPhoto()
    else if key = "down"
        reveal(true)
    else
        return false
    end if
    return true
end function

sub clearGallery()
    m.photos = []
    m.current = ""
    m.currentKey = ""
    m.index = 0
    m.picture.uri = ""
    m.details.visible = false
    m.top.findNode("empty").visible = not m.top.saverMode
    for each id in m.cache
        DeleteFile("tmp:/" + id + ".jpg")
    end for
    m.cache = []
end sub
