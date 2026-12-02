"""验证已归档的壳项目继续影响同族仓库建档。变异仅写入隔离副本。"""
from _isolated import check_mutation, isolated_backend


def main() -> int:
    with isolated_backend('prjtype-') as (base, env):
        check_mutation(base, env, 'app/mod01_projects/archive.py',
                       'manual_override = TYPE_SHELL if name in shells_in_archive else None',
                       'manual_override = None',
                       'tests/test_acc_prj_type.py::test_人工纠正过的壳_同族仓库在建行时按壳处理')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
