#!/bin/sh
# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
# Assemble the server and the utilities used by its health, backup and disk checks.
set -eu
root=/runtime
install -d "$root/usr/bin" "$root/usr/lib" "$root/etc" "$root/var/lib/dpkg"
ln -s usr/bin "$root/bin"
ln -s usr/lib "$root/lib"
if [ -d /lib64 ]; then
    install -d "$root/usr/lib64"
    ln -s usr/lib64 "$root/lib64"
fi

# Keep the original shared object and the loader's lookup name, and record the
# Debian package for each copied file. The package database feeds image scanners.
copy_packaged_file() {
    requested=$1
    real=$(realpath "$requested")
    lookup=$(realpath "$(dirname "$requested")")/$(basename "$requested")
    install -d "$root$(dirname "$real")" "$root$(dirname "$lookup")"
    cp -p "$real" "$root$real"
    if [ "$real" != "$lookup" ]; then
        ln -sf "$real" "$root$lookup"
    fi
    if ! owner=$(dpkg-query -S "$real" 2>/dev/null); then
        owner=$(dpkg-query -S "${real#/usr}")
    fi
    printf '%s\n' "${owner%%: /*}" >> /tmp/runtime-packages
}

libraries() {
    ldd -r "$1" > /tmp/linkage
    if grep -E 'not found|undefined symbol' /tmp/linkage; then exit 1; fi
    awk '{for (i=1;i<=NF;i++) if (substr($i,1,1)=="/") print $i}' /tmp/linkage
}

: > /tmp/runtime-packages
libraries /usr/local/bin/chroma > /tmp/runtime-files
for command in dumb-init sh bash df ls cat tar; do
    file=$(command -v "$command")
    printf '%s\n' "$file" >> /tmp/runtime-files
    libraries "$file" >> /tmp/runtime-files
done
printf '%s\n' /usr/lib/os-release /etc/debian_version >> /tmp/runtime-files
sort -u /tmp/runtime-files > /tmp/runtime-files.sorted
while read -r file; do copy_packaged_file "$file"; done < /tmp/runtime-files.sorted

ln -s /proc/mounts "$root/etc/mtab"
ln -s ../usr/lib/os-release "$root/etc/os-release"
cp /etc/nsswitch.conf "$root/etc/"
printf 'nobody:x:65534:65534:nobody:/nonexistent:/bin/sh\n' > "$root/etc/passwd"
printf 'nogroup:x:65534:\n' > "$root/etc/group"
install -d "$root/usr/share/doc" "$root/usr/share/common-licenses"
cp -aL /usr/share/common-licenses/. "$root/usr/share/common-licenses/"
sort -u /tmp/runtime-packages > /tmp/runtime-packages.sorted
while read -r package; do
    dpkg-query -s "$package" >> "$root/var/lib/dpkg/status"
    printf '\n' >> "$root/var/lib/dpkg/status"
    name=${package%%:*}
    install -D -m 0644 "/usr/share/doc/$name/copyright" "$root/usr/share/doc/$name/copyright"
done < /tmp/runtime-packages.sorted

install -d "$root/usr/local/bin"
install -m 0555 /usr/local/bin/chroma "$root/usr/local/bin/chroma"
cp -a /usr/share/doc/koinon-chroma "$root/usr/share/doc/"
install -d -o 65534 -g 65534 "$root/data"
install -d -m 1777 "$root/tmp"
chroot "$root" /bin/sh -ec 'df -Pk /data; tar --version; bash --version; dumb-init --version'
