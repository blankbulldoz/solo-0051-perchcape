"""镜像、共享层与区级拉取事实的归一化。"""
from .errors import InputError
from .fields import array, identity, integer, obj, text, texts


def read_layers(raw):
    layers = []
    seen = set()
    for entry in array(raw, '镜像层'):
        data = obj(entry, '镜像层')
        name = text(data.get('name'), '镜像层名')
        if name in seen:
            raise InputError(f'镜像层 {name} 重复声明')
        seen.add(name)
        size = integer(data.get('size'), f'{name} 层大小 MiB', 1, 1_000_000_000)
        layers.append(dict(name=name, size=size))
    if not layers:
        raise InputError('镜像至少需要一个层')
    return sorted(layers, key=lambda item: item['name'])


def read_images(raw, known_layers):
    images = []
    names = set()
    for entry in array(raw, '镜像清单'):
        data = obj(entry, '镜像')
        name = text(data.get('name'), '镜像名')
        if name in names:
            raise InputError(f'镜像 {name} 重复声明')
        names.add(name)
        layers = texts(data.get('layers'), f'{name} 镜像层')
        unknown = sorted(set(layers) - known_layers)
        if unknown:
            raise InputError(f'镜像 {name} 引用未知层 {", ".join(unknown)}')
        if not layers:
            raise InputError(f'镜像 {name} 至少需要一个层')
        images.append(dict(name=name, layers=layers))
    if len({item['name'] for item in images}) != len(images):
        raise InputError('镜像清单含重复对象')
    return sorted(images, key=lambda item: item['name'])


def read_caches(raw, nodes):
    result = {}
    entries = raw if isinstance(raw, dict) else array(raw or [], '节点镜像缓存')
    if isinstance(raw, dict):
        iterator = (dict(node=name, images=held) for name, held in sorted(raw.items()))
    else:
        iterator = (obj(entry, '节点镜像缓存') for entry in entries)
    for data in iterator:
        name = identity(data.get('node'), '缓存节点名')
        if name not in nodes:
            raise InputError(f'缓存引用未知节点 {name}')
        if name in result:
            raise InputError(f'节点 {name} 的镜像缓存重复声明')
        result[name] = texts(data.get('images') or [], f'{name} 已缓存镜像')
    for name in nodes:
        result.setdefault(name, [])
    return dict(sorted(result.items()))


def read_throughput(raw, zones):
    result = {}
    if isinstance(raw, dict):
        iterator = (dict(zone=zone, **rates) for zone, rates in sorted(raw.items()))
    else:
        iterator = (obj(entry, '区级拉取吞吐') for entry in array(raw or [], '区级拉取吞吐'))
    for data in iterator:
        zone = text(data.get('zone'), '吞吐区名')
        if zone not in zones:
            raise InputError(f'吞吐引用未知区 {zone}')
        if zone in result:
            raise InputError(f'区 {zone} 的拉取吞吐重复声明')
        result[zone] = dict(
            local=integer(data.get('local'), f'{zone} 区内拉取 MiB/分钟', 0, 1_000_000_000),
            cross=integer(data.get('cross'), f'{zone} 跨区拉取 MiB/分钟', 0, 1_000_000_000))
    for zone in zones:
        result.setdefault(zone, dict(local=0, cross=0))
    return dict(sorted(result.items()))


def read_windows(raw, nodes):
    result = {}
    if isinstance(raw, dict):
        iterator = (dict(node=name, minutes=minutes) for name, minutes in sorted(raw.items()))
    else:
        iterator = (obj(entry, '节点准备窗口') for entry in array(raw or [], '节点准备窗口'))
    for data in iterator:
        name = identity(data.get('node'), '准备窗口节点名')
        if name not in nodes:
            raise InputError(f'准备窗口引用未知节点 {name}')
        if name in result:
            raise InputError(f'节点 {name} 的准备窗口重复声明')
        result[name] = integer(data.get('minutes'), f'{name} 可用准备分钟', 0, 10_080)
    for name in nodes:
        result.setdefault(name, 0)
    return dict(sorted(result.items()))


def read(raw, nodes, zones, workloads, pods):
    """解析预热事实；返回 None 表示快照未声明镜像预热信息。"""
    if not isinstance(raw, dict) or not raw:
        return None
    data = raw
    layers = read_layers(data.get('layers'))
    layer_sizes = {item['name']: item['size'] for item in layers}
    images = read_images(data.get('images'), set(layer_sizes))
    image_names = {item['name'] for item in images}
    # 工作负载与镜像绑定；接受输入列表或归一化后的映射两种形态。
    workload_image = {}
    raw_bindings = data.get('workload_images') or []
    if isinstance(raw_bindings, dict):
        binding_iter = (dict(namespace=key.split('/', 1)[0], workload=key.split('/', 1)[1], image=image)
                        for key, image in sorted(raw_bindings.items()))
    else:
        binding_iter = (obj(entry, '工作负载镜像绑定') for entry in array(raw_bindings, '工作负载镜像绑定'))
    for binding in binding_iter:
        key = f"{identity(binding.get('namespace'), '命名空间')}/{identity(binding.get('workload'), '工作负载名')}"
        if key not in workloads:
            raise InputError(f'镜像绑定引用未知工作负载 {key}')
        image = text(binding.get('image'), '镜像名')
        if image not in image_names:
            raise InputError(f'工作负载 {key} 绑定未知镜像 {image}')
        if key in workload_image:
            raise InputError(f'工作负载 {key} 的镜像绑定重复声明')
        workload_image[key] = image
    managed_owners = {f"{pod['namespace']}/{pod['owner']}" for pod in pods
                      if pod['mode'] == 'managed' and pod['owner']}
    missing = sorted(managed_owners - set(workload_image))
    if missing:
        raise InputError(f'托管工作负载缺少镜像绑定 {", ".join(missing)}')
    caches = read_caches(data.get('caches'), nodes)
    unknown_images = sorted({image for held in caches.values() for image in held} - image_names)
    if unknown_images:
        raise InputError(f'节点缓存引用未知镜像 {", ".join(unknown_images)}')
    throughput = read_throughput(data.get('throughput'), zones)
    windows = read_windows(data.get('windows'), nodes)
    return dict(layers=layers, images=images,
                workload_images=dict(sorted(workload_image.items())),
                caches=caches, throughput=throughput, windows=windows)
