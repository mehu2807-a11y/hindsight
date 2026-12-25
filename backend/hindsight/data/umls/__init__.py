"""Optional UMLS Metathesaurus / PVLens backup adapter."""

from hindsight.data.umls.loader import UmlsIndex, build_sqlite_index, get_umls_index

__all__ = ["UmlsIndex", "build_sqlite_index", "get_umls_index"]
