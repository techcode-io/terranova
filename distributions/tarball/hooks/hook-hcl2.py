#
# Copyright 2023-2025 Elasticsearch B.V.
# Copyright 2026-present Adrien Mannocci
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#    http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.
#
"""
PyInstaller hook for `hcl2`: bundle its grammar, but not its compiled grammar cache.

That cache is keyed by its absolute path, so a copy made at build time is never
valid once installed. Terranova keeps it under the user's home instead.
"""

from PyInstaller.utils.hooks import collect_data_files

datas = collect_data_files("hcl2", includes=["*.lark"])
