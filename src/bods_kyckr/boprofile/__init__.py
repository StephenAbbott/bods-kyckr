"""Kyckr UBO Register Profile (``BOProfile_v2``) input.

The second Kyckr input this package reads, beside UBO Verify V2. UBO Verify
is Kyckr's own derived ownership tree for a case; a BO profile is what a
company declared to the central register of beneficial owners in its country
(France, Denmark and Finland at launch), with each normalised value kept next
to the register's own wording.

- :mod:`.reader` reads saved profiles from disk.
- :mod:`.client` orders, polls and downloads a profile from the API.
- :mod:`.transform` maps a profile to BODS 0.4 statements.
"""

from bods_kyckr.boprofile.reader import is_bo_profile, read_bo_profiles
from bods_kyckr.boprofile.transform import transform_profile

__all__ = ["is_bo_profile", "read_bo_profiles", "transform_profile"]
