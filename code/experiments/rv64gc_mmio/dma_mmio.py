# Provider progression is driven by the Renode monitor between virtual-time slices.
if request.IsInit:
    bus = self.GetMachine().SystemBus
    registers = [[0] * 9 for _ in range(3)]
    tick, scenario = 0, 0
elif request.IsRead:
    offset = int(request.Offset)
    if offset == 0xe0:
        request.Value = tick
    elif offset == 0xe4:
        request.Value = scenario
    else:
        channel, index = divmod(offset // 4, 16)
        request.Value = registers[channel][index]
elif request.IsWrite:
    offset = int(request.Offset)
    if offset == 0xe4:
        scenario = int(request.Value)
    elif offset == 0xe0:
        tick += 1
        for channel, r in enumerate(registers):
            src, dst, identity, state, abort, isolate, stop, writes, finished = r
            if state and not finished:
                bus.WriteBytes(bus.ReadBytes(src + 64 * writes, 64), dst + 64 * writes)
                r[7] += 1
                self.InfoLog("DMA_WRITE ch=%d tick=%d chunk=%d" % (channel, tick, writes))
                if channel == 2 and r[7] == 4:
                    r[8] = 1
                elif channel == 0 and abort and (scenario == 0 or (scenario == 1 and isolate)):
                    r[6], r[8] = identity, 1
                    self.InfoLog("STOP_ACK ch=0 tick=%d generation=%d" % (tick, identity))
    else:
        channel, index = divmod(offset // 4, 16)
        registers[channel][index] = int(request.Value)
        if index in (4, 5):
            self.InfoLog("RECOVERY ch=%d register=%d tick=%d" % (channel, index, tick))
