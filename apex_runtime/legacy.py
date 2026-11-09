"""Frozen migration compatibility, used ONLY in an isolated maintenance process.

The web application never installs an `app` alias and never swaps sys.modules.
Applied migration files remain byte-for-byte intact.
"""
import importlib
import importlib.abc
import importlib.util
import sys


class AliasFinder(importlib.abc.MetaPathFinder, importlib.abc.Loader):
    def __init__(self, package):self.package=package
    def find_spec(self, fullname, path=None, target=None):
        if fullname=='app' or fullname.startswith('app.'):
            real=self.package+fullname[3:]
            spec=importlib.util.find_spec(real)
            if spec:return importlib.util.spec_from_loader(fullname,self,is_package=spec.submodule_search_locations is not None)
    def create_module(self,spec):return importlib.import_module(self.package+spec.name[3:])
    def exec_module(self,module):pass


def install(workspace):
    from .application import PACKAGES
    package=PACKAGES[workspace]
    existing=sys.modules.get('app')
    if existing is not None and existing is not sys.modules.get(package):
        raise RuntimeError('Migration aliases may target only one workspace per maintenance process.')
    for name,module in tuple(sys.modules.items()):
        if name==package or name.startswith(package+'.'):
            sys.modules['app'+name[len(package):]]=module
    sys.meta_path.insert(0,AliasFinder(package))
