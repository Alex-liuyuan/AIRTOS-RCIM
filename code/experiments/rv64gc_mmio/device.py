# IronPython peripheral loaded by Renode. The register interface programs
# one old descriptor. A fixture trigger drives its final full-range write.
if request.IsInit:
    source = 0
    destination = 0
    length = 0
    descriptor = None
    state = 0
    sysbus = self.GetMachine().SystemBus
elif request.IsRead:
    request.Value = state if request.Offset == 16 else 0
elif request.IsWrite:
    value = request.Value
    if request.Offset == 0:
        source = value
    elif request.Offset == 4:
        destination = value
    elif request.Offset == 8:
        length = value
    elif request.Offset == 12:
        if value == 1:
            if length > 4096 or not 0x80000000 <= source <= 0x80300000 - length or not 0x80000000 <= destination <= 0x80300000 - length:
                raise ValueError("DMA descriptor outside the fixture bounds")
            descriptor = (source, destination, length)
            state = 0
        elif value == 2 and descriptor is not None and state == 0:
            src, dst, size = descriptor
            sysbus.WriteBytes(sysbus.ReadBytes(src, size), dst)
            state = 1
            self.InfoLog("DMA_WRITE %08X %08X %d" % (src, dst, size))
        elif value == 3 and state == 1:
            state = 2
            self.InfoLog("DMA_STOP %08X %d" % (descriptor[1], descriptor[2]))
