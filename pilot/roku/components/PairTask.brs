sub init()
    m.top.functionName = "pairDevice"
end sub

function contact(path as string, secret as string, file as string) as object
    x = CreateObject("roUrlTransfer")
    port = CreateObject("roMessagePort")
    x.setPort(port)
    x.setCertificatesFile("common:/certs/ca-bundle.crt")
    x.initClientCertificates()
    x.setUrl(m.top.baseUrl + path)
    if secret <> "" then x.addHeader("Authorization", "Bearer " + secret)
    if file <> ""
        started = x.asyncGetToFile(file)
    else
        x.addHeader("Content-Type", "application/json")
        started = x.asyncPostFromString("{}")
    end if
    if started
        ev = wait(10000, port)
        if type(ev) = "roUrlEvent"
            if ev.getResponseCode() = 410 then return {expired:true}
            if ev.getResponseCode() = 200
                if file <> "" then return {saved:true}
                data = ParseJson(ev.getString())
                if type(data) = "roAssociativeArray" then return data
            end if
        else
            x.asyncCancel()
        end if
    end if
    return {}
end function

sub pairDevice()
    while true
        challenge = contact("/pair/start", "", "")
        if challenge.secret <> invalid and challenge.code <> invalid
            file = "tmp:/pair_" + challenge.code + ".png"
            image = contact("/pair/qr/" + challenge.code, "", file)
            if image.saved = invalid then file = ""
            m.top.result = {code:challenge.code, page:challenge.page, uri:file}
            for attempt = 1 to 200
                sleep(3000)
                response = contact("/pair/poll", challenge.secret, "")
                if response.token <> invalid
                    m.top.result = response
                    if file <> "" then DeleteFile(file)
                    return
                end if
                if response.expired <> invalid then exit for
            end for
            if file <> "" then DeleteFile(file)
        else
            m.top.result = {offline:true}
            sleep(15000)
        end if
    end while
end sub
