sub init()
    m.top.backgroundUri = ""
    m.top.backgroundColor = "0x101C24FF"
    m.top.setFocus(true)
    m.config = ParseJson(ReadAsciiFile("pkg:/config.json"))
    m.cache = []
    m.photos = []
    m.index = 0
    m.paused = false
    m.captionOn = true
    m.busy = false
    m.current = ""
    m.picture = m.top.findNode("picture")
    m.details = m.top.findNode("details")
    m.notice = m.top.findNode("notice")
    m.slide = m.top.findNode("slide")
    m.slide.observeField("fire", "advance")
    m.slide.control = "start"
    if m.config.url = ""
        m.photos = m.config.photos
        m.notice.text = "OFFLINE DEMO"
        showPhoto()
        return
    end if
    m.feed = m.top.findNode("feedTask")
    m.image = m.top.findNode("imageTask")
    m.feed.config = m.config
    m.image.config = m.config
    m.feed.observeField("result", "feedReady")
    m.image.observeField("result", "imageReady")
    timer = m.top.findNode("refresh")
    timer.observeField("fire", "refresh")
    timer.control = "start"
    refresh()
end sub

sub refresh()
    if m.feed.state <> "run" then m.feed.control = "run"
end sub

sub feedReady()
    result = m.feed.result
    if result.denied
        clearGallery()
        m.notice.text = ""
        m.top.findNode("status").text = "TV access ended. Ask your household for a new pilot package."
        return
    end if
    if not result.ok
        m.notice.text = "Connection lost   •   Retrying"
        m.top.findNode("status").text = "Check the server address and TV connection."
        return
    end if
    m.notice.text = ""
    incoming = result.photos
    if incoming.count() = 0
        clearGallery()
        m.top.findNode("status").text = "Text a photo to " + m.config.number + " to begin."
        return
    end if
    if m.photos.count() > 0
        if incoming[0].id = m.photos[0].id and incoming.count() = m.photos.count()
            if m.current = "" and not m.busy then showPhoto()
            return
        end if
    end if
    keep = []
    for each id in m.cache
        present = false
        for each item in incoming
            if item.id = id then present = true
        end for
        if present
            keep.push(id)
        else
            DeleteFile("tmp:/" + id + ".jpg")
        end if
    end for
    m.cache = keep
    m.index = 0
    if m.paused and m.photos.count() > 0
        for i = 0 to incoming.count() - 1
            if incoming[i].id = m.current then m.index = i
        end for
    end if
    m.photos = incoming
    showPhoto()
end sub

sub showPhoto()
    if m.photos.count() = 0 then return
    m.slide.control = "stop"
    m.slide.control = "start"
    item = m.photos[m.index]
    if m.config.url = ""
        display(item.path)
    else if item.id = m.current
        display(m.picture.uri)
    else if not m.busy
        for each cached in m.cache
            if cached = item.id
                display("tmp:/" + cached + ".jpg")
                return
            end if
        end for
        m.busy = true
        m.image.photoId = item.id
        m.image.control = "run"
    end if
end sub

sub imageReady()
    m.busy = false
    result = m.image.result
    if m.photos.count() = 0
        if result.ok then DeleteFile(result.path)
        return
    end if
    if result.id <> m.photos[m.index].id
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
    m.picture.uri = path
    m.top.findNode("empty").visible = false
    m.top.findNode("name").text = item.sender
    m.top.findNode("caption").text = item.caption
    counter = (m.index + 1).toStr() + "  /  " + m.photos.count().toStr()
    if m.paused then counter = "Paused     " + counter
    m.top.findNode("count").text = counter
    m.details.visible = m.captionOn
end sub

sub advance()
    if not m.paused and not m.busy then moveBy(1)
end sub

sub moveBy(delta as integer)
    n = m.photos.count()
    if n = 0 then return
    m.index = (m.index + delta + n) mod n
    showPhoto()
end sub

function onKeyEvent(key as string, press as boolean) as boolean
    if not press then return false
    if key = "right"
        moveBy(1)
    else if key = "left"
        moveBy(-1)
    else if key = "play" or key = "OK"
        m.paused = not m.paused
        showPhoto()
    else if key = "down"
        m.captionOn = not m.captionOn
        m.details.visible = m.captionOn and m.photos.count() > 0
    else
        return false
    end if
    return true
end function

sub clearGallery()
    m.photos = []
    m.current = ""
    m.index = 0
    m.picture.uri = ""
    m.details.visible = false
    m.top.findNode("empty").visible = true
    for each id in m.cache
        DeleteFile("tmp:/" + id + ".jpg")
    end for
    m.cache = []
end sub
