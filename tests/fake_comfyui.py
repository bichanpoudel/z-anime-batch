"""A stand-in for ComfyUI's web API: makes small gradient PNGs, no GPU and no model needed.

    python tests/fake_comfyui.py [port]
"""
import json
import struct
import sys
import uuid
import zlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


def png(seed, w=672, h=384):
    a, b, c = seed % 200, seed // 7 % 200, seed // 49 % 200
    rows = b"".join(b"\0" + bytes(v for x in range(w) for v in (
        (a + y * 50 // h) % 256, (b + x * 55 // w) % 256, (c + (x + y) * 50 // (w + h)) % 256)) for y in range(h))

    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b""))


LISTS = {"CheckpointLoaderSimple": {"ckpt_name": ["z-anime-distill-8step-aio-fp8.safetensors"]},
         "UNETLoader": {"unet_name": ["z_image_turbo_int8_convrot.safetensors"]},
         "CLIPLoader": {"clip_name": ["qwen_3_4b_fp8_mixed.safetensors"]},
         "VAELoader": {"vae_name": ["ae.safetensors"]},
         "KSampler": {"sampler_name": ["euler", "res_multistep"], "scheduler": ["simple", "beta"]}}


class Server(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, port=0):
        super().__init__(("127.0.0.1", port), Handler)
        self.jobs, self.prompts, self.fail_once = {}, [], set()


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, data, kind="application/json"):
        body = data if isinstance(data, bytes) else json.dumps(data).encode()
        self.send_response(200)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        path = self.path.split("?")[0].strip("/").split("/")
        if path[0] == "object_info":
            self.reply({path[1]: {"input": {"required": {k: [v] for k, v in LISTS.get(path[1], {}).items()}}}})
        elif path[0] == "history":
            job = self.server.jobs.get(path[1])
            self.reply({path[1]: job} if job else {})
        elif path[0] == "view":
            self.reply(png(zlib.crc32(self.path.encode())), "image/png")
        elif path[0] == "queue":
            self.reply({"queue_running": [], "queue_pending": []})
        else:
            self.reply({})

    def do_POST(self):
        data = json.loads(self.rfile.read(int(self.headers["Content-Length"])) or b"{}")
        if self.path != "/prompt":
            return self.reply({})
        wf, pid = data["prompt"], uuid.uuid4().hex
        text = wf["2"]["inputs"]["text"]
        self.server.prompts.append(wf)
        bad = next((f for f in self.server.fail_once if f in text), None)
        if bad:
            self.server.fail_once.discard(bad)
            self.server.jobs[pid] = {"status": {"status_str": "error", "messages": [
                ["execution_error", {"node_type": "KSampler", "exception_message": "test failure"}]]}}
        else:
            self.server.jobs[pid] = {"status": {"completed": True}, "outputs": {"7": {"images": [
                {"filename": f"{pid}_{i}.png", "type": "temp"} for i in range(wf["4"]["inputs"]["batch_size"])]}}}
        self.reply({"prompt_id": pid})


if __name__ == "__main__":
    Server(int(sys.argv[1]) if len(sys.argv) > 1 else 8188).serve_forever()
