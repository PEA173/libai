"""读上游 GPU 发布包结构（只读，不下载入库）：llama.cpp Windows 包的文件名 + 体积。"""
import io, json, os, sys, tempfile, urllib.request, zipfile

TAG = 'b11954'
ASSETS = {
    'vulkan': f'https://github.com/ggml-org/llama.cpp/releases/download/{TAG}/llama-{TAG}-bin-win-vulkan-x64.zip',
    'cuda12': f'https://github.com/ggml-org/llama.cpp/releases/download/{TAG}/llama-{TAG}-bin-win-cuda-12.4-x64.zip',
}

class HttpFile(io.RawIOBase):
    """用 HTTP Range 直接读 zip 中央目录，不整包下载。"""
    def __init__(self, url, block=1 << 20):
        self.url = url
        self.block = block
        self.pos = 0
        req = urllib.request.Request(url, method='HEAD')
        with urllib.request.urlopen(req, timeout=30) as r:
            self.size = int(r.headers['Content-Length'])
        self.cache_start = -1
        self.cache = b''

    def _fill(self, start):
        end = min(start + self.block - 1, self.size - 1)
        req = urllib.request.Request(self.url, headers={'Range': f'bytes={start}-{end}'})
        with urllib.request.urlopen(req, timeout=60) as r:
            self.cache = r.read()
        self.cache_start = start
        return len(self.cache)

    def readable(self):
        return True
    def seekable(self):
        return True
    def seek(self, offset, whence=0):
        if whence == 0:
            self.pos = offset
        elif whence == 1:
            self.pos += offset
        else:
            self.pos = self.size + offset
        return self.pos
    def tell(self):
        return self.pos
    def readinto(self, b):
        n = len(b)
        if self.pos >= self.size:
            return 0
        if not (self.cache_start <= self.pos < self.cache_start + len(self.cache)):
            self._fill(self.pos)
        off = self.pos - self.cache_start
        chunk = self.cache[off:off + n]
        b[:len(chunk)] = chunk
        self.pos += len(chunk)
        return len(chunk)

def dump(name, zf):
    items = []
    for info in zf.infolist():
        items.append({'file': info.filename, 'uncompressed_mb': round(info.file_size / 1048576, 2),
                      'in_zip_mb': round(info.compress_size / 1048576, 2)})
    print(f'== {name}: {len(items)} files')
    for it in sorted(items, key=lambda x: -x['uncompressed_mb'])[:14]:
        print('   ', it['file'], it['uncompressed_mb'], 'MB')
    return items

out = {}
for name, url in ASSETS.items():
    try:
        f = HttpFile(url)
        zf = zipfile.ZipFile(io.BufferedReader(f))
        out[name] = dump(name, zf)
    except Exception as e:
        print(f'!! {name} failed: {type(e).__name__}: {e}')
print(json.dumps({k: len(v) for k, v in out.items()}, ensure_ascii=False))
