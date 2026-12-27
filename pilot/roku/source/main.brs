sub Main()
    showGallery(false)
end sub

sub RunScreenSaver()
    showGallery(true)
end sub

sub showGallery(saver as boolean)
    screen = CreateObject("roSGScreen")
    port = CreateObject("roMessagePort")
    screen.SetMessagePort(port)
    scene = screen.CreateScene("GalleryScene")
    scene.saverMode = saver
    scene.launch = true
    screen.Show()
    while true
        event = wait(0, port)
        if type(event) = "roSGScreenEvent" then
            if event.IsScreenClosed() then return
        end if
    end while
end sub
