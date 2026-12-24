"""Full MCP exercise with an isolated video test pattern and fake input endpoints."""
import asyncio
import json
from pathlib import Path
import sys
import time
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

BASE = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE))


def serve():
    import server
    import interrupt
    from test_setup import Sandbox
    from portal import Capture, GLib
    import threading

    class Virtual(Sandbox):
        def start(self):
            self.capture.close()
            self.capture = Capture('videotestsrc is-live=true pattern=white ! video/x-raw,'
                'width=1280,height=720,framerate=10/1 ! textoverlay name=overlay '
                'text="Starting process" font-desc="Sans 32" color=4278190080 '
                'draw-shadow=false draw-outline=false valignment=center halignment=center')
            self.native = self.capture.sample()[1]
            self.overlay = self.capture.pipeline.get_by_name("overlay")

        def pointer(self,*args):
            super().pointer(*args)
            self.overlay.set_property("text","Export complete")

    # A pipe substitutes for a physical activity descriptor. No real input access.
    import os, tempfile
    with tempfile.TemporaryDirectory() as tmp:
        fifo = Path(tmp) / "activity"
        os.mkfifo(fifo)
        interrupt.physical_devices = lambda: [fifo]
        interrupt.inform = lambda *_: None
        server.Session = Virtual
        loop=GLib.MainLoop()
        GLib.timeout_add(75,server.expire)
        threading.Thread(target=loop.run,daemon=True).start()
        try:
            server.server.run()
        finally:
            server.desktop_stop()
            loop.quit()


async def main():
    params = StdioServerParameters(command=sys.executable,
                 args=["-I",str(BASE/"test_stream.py"),"--fake"],cwd=BASE)
    async with stdio_client(params) as (reader,writer):
        async with ClientSession(reader,writer) as client:
            await client.initialize()
            async def call(name, **args):
                result = await client.call_tool("desktop_"+name,args,read_timeout_seconds=10)
                if result.is_error:
                    raise RuntimeError(result.content[0].text)
                return result.content

            await call("start")
            try:
                initial = await call("observe",wait_text="Starting process",timeout_s=4)
                state = json.loads(initial[0].text)
                assert state["condition_met"] and initial[-1].type=="image", state
                start=time.monotonic()
                response=await call("pointer",x=350,y=210,action="left",show_result=True)
                assert response[-1].type=="image"
                change=await call("observe",after_revision=state["revision"],
                                  wait_text="Export complete",timeout_s=4,include_image=False)
                info=json.loads(change[0].text)
                assert info["condition_met"] and info["lines"] and len(change)==1, info
                print("Live OCR on generated stream detected Export complete after",
                      round((time.monotonic()-start)*1000),"ms")
                writing=asyncio.create_task(client.call_tool("desktop_type",{"text":"a"*250}))
                await asyncio.sleep(0.12)
                t=time.monotonic()
                await call("pause")
                result=await writing
                assert result.is_error and "paused" in result.content[0].text
                print("MCP pause to interrupted typing result",round((time.monotonic()-t)*1000,2),"ms")
                assert (await client.call_tool("desktop_key",{"key":"a"})).is_error
                await call("resume")
                assert (await client.call_tool("desktop_key",{"key":"a"})).is_error
                await call("observe")
                await call("key",key="a")
                waiter=asyncio.create_task(client.call_tool("desktop_observe",{"wait_text":"No match","timeout_s":20}))
                await asyncio.sleep(0.15)
                await call("stop")
                assert (await asyncio.wait_for(waiter,2)).is_error
                print("Pause, resume, fresh-frame gate, concurrent stop and blocked watch passed.")
            finally:
                await call("stop")


if __name__=="__main__":
    if "--fake" in sys.argv:
        serve()
    else:
        asyncio.run(main())
