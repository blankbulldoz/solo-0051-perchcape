from .fields import identity


def scoped(data):
    return f'{data["namespace"]}/{data["name"]}'


def read_scope(data):
    return dict(namespace=identity(data.get('namespace'), '命名空间'),
                name=identity(data.get('name'), '对象名称'))
