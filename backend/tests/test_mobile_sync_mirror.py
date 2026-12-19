import asyncio
from app.api.mobile_sync import MobileSyncHub, _valid_screen_frame


class FakeWS:
    def __init__(self):
        self.msgs = []

    async def accept(self):
        pass

    async def send_json(self, m):
        self.msgs.append(m)


def test_screen_frame_only_to_mobile():
    async def run():
        hub = MobileSyncHub()
        pc, pc2, mb = FakeWS(), FakeWS(), FakeWS()
        await hub.connect(pc, 'pc1', 'pc', 'PC')
        await hub.connect(pc2, 'pc2', 'pc', 'PC2')
        await hub.connect(mb, 'm1', 'mobile', 'M')
        delivered = await hub.broadcast_to_room(
            'default_room', {'type': 'SCREEN_FRAME', 'frame': 'x'},
            exclude_device_id='pc1', only_device_types={'mobile'})
        assert delivered == 1
        assert not any(m.get('type') == 'SCREEN_FRAME' for m in pc2.msgs)
        assert any(m.get('type') == 'SCREEN_FRAME' for m in mb.msgs)
    asyncio.run(run())


def test_valid_screen_frame():
    assert _valid_screen_frame('data:image/jpeg;base64,' + 'A' * 200)
    assert not _valid_screen_frame('')
    assert not _valid_screen_frame('data:text/html;base64,' + 'A' * 200)
    assert not _valid_screen_frame('data:image/jpeg;base64,' + 'A' * 3_000_000)
