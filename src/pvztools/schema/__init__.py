"""Format layer: pure Python, cross-platform, zero dependencies.

Subpackages (imported explicitly; nothing is loaded eagerly here):
- ``enums``  PlantType / ZombieType / Scene and card/zombie letter maps
- ``timing`` authoritative timing constants and effect-offset helpers
- ``threats`` 僵尸威胁时刻表（硬/软波长），自己推波长的依据
- ``track``  轨道 DSL (shorthand + .pvzt) parser, AST, lint, expander, JSON codec
- ``lineup`` lineup model and codecs
"""
