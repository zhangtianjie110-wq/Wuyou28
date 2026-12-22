"""Private loopback RPC; the website never owns the external simulation runtime."""
import asyncio
import json
from pathlib import Path
from urllib.parse import urlsplit
import urllib.error
import urllib.request

PROTOCOL = 1
CONFIG = 'simulation-worker.json'


class SimulationUnavailable(RuntimeError):
    pass


def load_config(root):
    path = Path(root)/CONFIG
    if not path.exists():
        return None
    value = json.loads(path.read_text(encoding='utf-8-sig'))
    url = urlsplit(value['endpoint'])
    if (value.get('protocol') != PROTOCOL or url.scheme != 'http' or url.hostname != '127.0.0.1'
            or not url.port or url.username or url.password or url.path or url.query or url.fragment):
        raise ValueError('独立模拟执行器配置无效')
    token_path = (Path(root)/value['token_file']).resolve()
    if token_path.parent != Path(root).resolve():
        raise ValueError('独立模拟执行器凭据路径无效')
    token = token_path.read_text(encoding='utf-8').strip()
    if len(token) < 40 or not token.isascii() or not token.isalnum():
        raise ValueError('独立模拟执行器凭据无效')
    return dict(value, token=token)


class RemoteSimulation:
    simulation_only = True

    def __init__(self, config, user_id):
        self.config, self.user_id = config, user_id

    def _request(self, path, body=None):
        request = urllib.request.Request(self.config['endpoint']+path,
            data=json.dumps(body).encode() if body is not None else None,
            headers={'Authorization':'Bearer '+self.config['token'], 'Content-Type':'application/json'})
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        try:
            with opener.open(request,timeout=15) as response:
                result=json.loads(response.read())
        except urllib.error.HTTPError as error:
            if error.code == 400:
                raise ValueError(json.loads(error.read()).get('detail','模拟操作无效')) from None
            raise SimulationUnavailable('模拟执行器暂时无法响应，请检查状态后再操作；已有任务未被网站停止') from None
        except (OSError,ValueError):
            raise SimulationUnavailable('模拟执行器暂时无法响应，请检查状态后再操作；已有任务未被网站停止') from None
        return result

    async def health(self):
        result=await asyncio.to_thread(self._request,'/health')
        if result.get('protocol') != PROTOCOL or result.get('ok') is not True:
            raise SimulationUnavailable('模拟执行器协议不兼容')
        return result

    async def close(self):
        # Closing/restarting a website is deliberately not a worker command.
        return None
