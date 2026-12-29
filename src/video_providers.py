"""Сменный слой видеоматериалов; новый API подключается отдельным адаптером."""
from dataclasses import dataclass
from pathlib import Path

@dataclass(frozen=True)
class VideoAsset:
    url: str
    provider: str
    asset_id: str
    license_name: str = ''
    local_path: Path | None = None
    motion: dict | None = None

class VideoProvider:
    name = 'base'
    free_only = False
    def search(self, query, orientation, target_width, used):
        raise NotImplementedError

class ProviderRegistry:
    def __init__(self):
        self._providers = {}
    def register(self, provider):
        if not getattr(provider, 'free_only', False):
            raise ValueError('Провайдер без подтверждённой бесплатной модели запрещён')
        if not getattr(provider, 'name', None):
            raise ValueError('У провайдера должно быть имя')
        if not callable(getattr(provider, 'search', None)):
            raise ValueError('У провайдера должен быть реализован search()')
        self._providers[provider.name] = provider
    def get(self, name):
        return self._providers.get(name)
    def names(self):
        return tuple(self._providers)

registry = ProviderRegistry()

def validate_asset(asset):
    if not isinstance(asset, VideoAsset) or asset.local_path is not None or not asset.url.startswith(('https://', 'http://')):
        raise ValueError('Провайдер вернул некорректный видеоматериал')
    if not asset.provider or not asset.asset_id or not asset.license_name:
        raise ValueError('У видеоматериала отсутствуют сведения об источнике')
    return asset
