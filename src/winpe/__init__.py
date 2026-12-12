"""Building the Windows base disk inside a setup VM that boots Windows PE. The host only writes files and CD images;
the new disk is partitioned, filled and made bootable by Windows PE inside the VM, never on the host."""
