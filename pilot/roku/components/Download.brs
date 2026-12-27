sub init()
    m.top.functionName = "download"
end sub

sub download()
    config = m.top.config
    id = m.top.photoId
    xfer = CreateObject("roUrlTransfer")
    port = CreateObject("roMessagePort")
    xfer.SetPort(port)
    xfer.SetCertificatesFile("common:/certs/ca-bundle.crt")
    xfer.InitClientCertificates()
    xfer.AddHeader("Authorization", "Bearer " + config.token)
    result = {ok: false, id: id, denied: false, route: m.top.requestPath}
    xfer.SetUrl(config.url + m.top.requestPath)
    if id = ""
        started = xfer.AsyncGetToString()
    else
        path = "tmp:/" + id + ".jpg"
        started = xfer.AsyncGetToFile(path)
    end if
    if started
        ev = wait(10000, port)
        if type(ev) = "roUrlEvent"
            result.denied = (ev.GetResponseCode() = 401 or ev.GetResponseCode() = 403)
            if ev.GetResponseCode() = 200
                if id = ""
                    data = ParseJson(ev.GetString())
                    if type(data) = "roAssociativeArray"
                        if type(data.photos) = "roArray"
                            result.ok = true
                            result.photos = data.photos
                            result.style = data.style
                        end if
                    end if
                else
                    result.ok = true
                    result.path = path
                end if
            end if
        else
            xfer.AsyncCancel()
        end if
    end if
    m.top.result = result
end sub
