import io, urllib.request, zipfile

TAG = 'b11954'
URL = f'https://github.com/ggml-org/llama.cpp/releases/download/{TAG}/llama-{TAG}-bin-win-cuda-12.4-x64.zip'

class HttpFile(io.RawIOBase):
    def __init__(self, url, block=4 << 20):
        self.url = url
        self.block = block
        self.pos = 0
        req = urllib.request.Request(url, method='HEAD')
        with urllib.request.urlopen(req, timeout=60) as r:
            self.size = int(r.headers['Content-Length'])
        self.cache_start = -1
        self.cache = b''
    def _fill(self, start):
        end = min(start + self.block - 1, self.size - 1)
        req = urllib.request.Request(self.url, headers={'Range': f'bytes={start}-{end}'})
        with urllib.request.urlopen(req, timeout=120) as r:
            self.cache = r.read()
        self.cache_start = start
    def readable(self): return True
    def seekable(self): return True
    def seek(self, offset, whence=0):
        self.pos = offset if whence == 0 else (self.pos + offset if whence == 1 else self.size + offset)
        return self.pos
    def tell(self): return self.pos
    def readinto(self, b):
        n = len(b)
        if self.pos >= self.size: return 0
        if not (self.cache_start <= self.pos < self.cache_start + len(self.cache)):
            self._fill(self.pos)
        off = self.pos - self.cache_start
        chunk = self.cache[off:off + n]
        b[:len(chunk)] = chunk
        self.pos += len(chunk)
        return len(chunk)

f = HttpFile(URL)
print('zip bytes', f.size)
zf = zipfile.ZipFile(io.BufferedReader(f))
rows = [(i.filename.replace(chr(92), '/'), round(i.file_size / 1048576, 2)) for i in zf.infolist()]
for name, mb in sorted(rows, key=lambda x: -x[1])[:14]:
    print('   ', name, mb, 'MB')
print('total files', len(rows))
print('done')
