"""List preferences bound only to this workspace's session and user."""
from apex_runtime.list_pagination import ListPagination
pagination = ListPagination('SIERRA_HEALTHCARE')
list_size = pagination.size
install = pagination.install
