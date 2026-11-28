from .errors import InputError
from .fields import identity, text


def scoped(data):
    return f'{data["namespace"]}/{data["name"]}'


def read_scope(data):
    return dict(namespace=identity(data.get('namespace'), '命名空间'),
                name=identity(data.get('name'), '对象名称'))


def read_scoped(value, field):
    result = text(value, field)
    parts = result.split('/')
    if len(parts) != 2 or not all(parts):
        raise InputError(f'{field} 必须是「命名空间/名称」形式')
    for part in parts:
        identity(part, field)
    return result
