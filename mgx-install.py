#!/usr/bin/env python3
"""Unofficial 8BitDo Ultimate MGX backport for jailbroken iOS/iPadOS 16.5.
status is read-only and is the default; check validates a candidate without writes.
install creates the validated profile; uninstall restores the original index.
Run from an interactive SSH-capable computer; turn the controller off during changes.
This targets only the tested copy of database 11.1.1. Nothing runs at boot.
The status command checks files, not the active cache or live game input.
"""
import argparse
import base64
import copy
import hashlib
import ipaddress
import os
from pathlib import Path
import plistlib
import re
import secrets
import shlex
import subprocess
import sys
import tempfile

HOST = None

def valid_host(value):
    """Accept a plain SSH alias, DNS name, IPv4 or IPv6, with optional user."""
    user, sep, host = value.rpartition('@')
    if sep and not re.fullmatch(r'[A-Za-z0-9_][A-Za-z0-9_.-]*', user):
        return False
    if ':' in host:
        try:
            return '%' not in host and bool(ipaddress.IPv6Address(host))
        except ValueError:
            return False
    return bool(re.fullmatch(r'[A-Za-z0-9_][A-Za-z0-9_.-]*', host))


def ssh_argv(command, *, tty=False):
    """Use a previously verified destination and no forwarded services."""
    require(HOST and valid_host(HOST), 'Invalid SSH destination.')
    return [
        'ssh', '-tt' if tty else '-T', '-a', '-x',
        '-o', 'StrictHostKeyChecking=yes', '-o', 'UpdateHostKeys=no',
        '-o', 'VerifyHostKeyDNS=no', '-o', 'ClearAllForwardings=yes',
        '-o', 'ControlPath=none', '-o', 'PermitLocalCommand=no',
        '--', HOST, command,
    ]

ASSET = "7ba82319c20b7eaae476f952f2b0fbb78232ca76"
ROOT = "/private/var/MobileAsset/AssetsV2/com_apple_MobileAsset_GameController_DB1"
BUNDLE = ROOT+"/"+ASSET+".asset/AssetData/GameControllers-Custom.bundle"
STOCK = ("/System/Library/PreinstalledAssetsV2/RequiredByOs/com_apple_MobileAsset_GameController_DB1/"
         "920edc751e30e8ba94a9a152ebd9954ed2c27f68.asset/AssetData/GameControllers-Custom.bundle/"
         "Personalities/8BitDo/SN30_Pro/v11720_p8449_r256.plist")
GCF = "/System/Library/PrivateFrameworks/GameControllerFoundation.framework/Info.plist"
MGX = "com.8BitDo.UltimateMGX.Bluetooth"
SUB = "Personalities/8BitDo/UltimateMGX/"
FRONT, BACK = [SUB+x+".plist" for x in ("Default","WithBackButtons")]
HASH = "672e6212d900941ab0f0c802f2d4052a03087baf87f561cf7d68041e5bd8a1c3"
PROFILE_HASH = "f0b01011caa12c437e3bf8d75d5d4a9f04c224ef5c9dcf0e8e5cca30e30296d8"
STATE = Path.home()/".local"/"state"/"mgx-install"/ASSET
LOCAL = SUB+"MGX16Local.plist"
BACKUP = ROOT+"/.mgx-original-7ba82319.plist"
PATH = "export PATH=/var/jb/usr/bin:/var/jb/bin:/usr/bin:/bin:/usr/sbin:/sbin; "

def require(ok,message):
    if not ok:
        raise ValueError(message)

def sha(b):
    return hashlib.sha256(b).hexdigest()

def load(b):
    require(0 < len(b) < 2000000, "Unexpected plist length")
    x=plistlib.loads(b)
    require(isinstance(x,dict),"Unexpected plist structure")
    return x

def save_like(original, obj):
    fmt=plistlib.FMT_BINARY if original.startswith(b'bplist00') else plistlib.FMT_XML
    data=plistlib.dumps(obj,fmt=fmt,sort_keys=False)
    require(load(data)==obj, "Serialization error")
    return data

def index(old, name=LOCAL):
    require(sha(old)==HASH, "Index differs from the verified original. Refusing to change it.")
    info=load(old)
    require(info['CFBundleIdentifier']=="com.apple.GameController.DB.HIDGameControllerMappings.Custom"
            and str(info['CFBundleVersion'])=='11.1.1', "Unexpected controller bundle")
    records=info["Devices"]
    matches=[i for i,e in enumerate(records) if e.get('Identifier')==MGX]
    require(len(records)==64 and len(matches)==1, "Unexpected controller list")
    i=matches[0]
    entry=records[i]
    require(entry['IOPropertyMatch']=={"VendorID":11720,"ProductID":8203,"VersionNumber":1}
            and str(entry["CompatibilityVersion"])=="10.1.36"
            and entry["Personalities"]==[BACK,FRONT], "Unexpected MGX entry")
    require(all(name not in r.get('Personalities',[]) for r in records), "Profile name already in use")
    info["Devices"][i]=dict(entry,Personalities=[name],CompatibilityVersion="10.1.32")
    out=save_like(old,info)
    check=load(out)
    check['Devices'][i]=entry
    require(check==load(old), "Unrelated change to index")
    return out

def nodes(obj):
    if isinstance(obj,dict):
        yield obj
        for value in obj.values():
            yield from nodes(value)
    if isinstance(obj,list):
        for value in obj:
            yield from nodes(value)

def layout(p):
    driver=p["Model"]["Driver"]
    rules={}
    for elem in driver["Elements"]:
        key=elem['Identifier']
        match=re.fullmatch(r'\s*\(?\s*UsageType\s*==\s*(\d+)\s*\)?\s+AND\s+\(?\s*UsageTypeIndex\s*==\s*(\d+)\s*\)?\s*',
                           elem['Predicate'],re.I)
        require(match and key not in rules, "Unrecognized predicate in "+str(key)+": "+str(elem['Predicate'])[:110])
        rules[key]=tuple(map(int,match.groups()))
    expected=({(1,i) for i in (0,1,3,4,6,7,10,11,12,13,14)} |
              {(2,i) for i in range(6)} | {(3,0)})
    require(len(rules)==18 and set(rules.values())==expected,"Unexpected HID input slots")
    fields={}
    for f in driver["Input"]["GamepadEventFields"]:
        idx=int(f["ExtendedIndex"])
        refs={n['ElementIdentifier'] for n in nodes(f["SourceExpression"]) if 'ElementIdentifier' in n}
        require(idx not in fields and len(refs)==1 and refs<=rules.keys(),
                "Expected one source control for output "+str(idx)+", found "+str(sorted(refs)))
        fields[idx]=next(iter(refs))
    require(set(fields)==set(range(25)) and set(fields.values())==set(rules),"Unexpected gamepad output layout")
    # Compare semantic positions, even if Apple's local variable names differ.
    semantic={}
    for e in p['Model']['PhysicalInput']['Elements']:
        for k,i in e.items():
            if not k.endswith('ValueSource'): continue
            i=int(i)
            require(i in fields and i not in semantic,"Unexpected repeated physical input source")
            semantic[i]=(str(e.get("LocalizedNameKey","")),k)
    return rules,fields,semantic

def baseline_profile(stock,default,verbose=True):
    src,ref=load(stock),load(default)
    require(str(src['CompatibilityVersion'])=="10.1.32" and src['Model']['ProductCategory']=="Generic HID",
            "Unexpected factory template")
    require(str(ref['CompatibilityVersion'])=="10.1.36" and ref['Model']['ProductCategory']=="HID",
            "Unexpected MGX default")
    a,af,ap=layout(src)
    b,bf,bp=layout(ref)
    if verbose:
        print("SN30 template and MGX use the same 18 HID slots.")
        print("Same input slot before conversion for",sum(a[af[i]]==b[bf[i]] for i in af),"of 25 outputs.")
    # Named physical controls give the best correspondence. ExtendedIndex is
    # the fallback for older localized names that differ between releases.
    common=set(ap.values()) & set(bp.values())
    byname={v:i for i,v in bp.items()}
    named=(len(ap)==len(bp)==len(common)==25 and all(v[0] for v in common))
    if verbose:
        print("Control matching by", "physical control and direction" if named else "ExtendedIndex (check controls manually)")
    relation={i:byname[ap[i]] if named else i for i in af}
    mapped={}
    for i,j in relation.items():
        key=af[i]
        target=b[bf[j]]
        require(a[key][0]==target[0] and mapped.setdefault(key,target)==target,
                "Layouts differ at output "+str(i)+". Cannot make a reliable conversion.")
    require(len(set(mapped.values()))==18,"Conversion would duplicate inputs")
    labels={v:k for k,v in a.items()}
    out=copy.deepcopy(src)
    # Use only the factory vocabulary, driver expressions, physical input
    # definitions and compatibility metadata. Reassign matching slot predicates.
    require(isinstance(src['Model'].get('ProductName'),str),"Unexpected product label")
    out['Model']['ProductName']="8BitDo Ultimate MGX"
    byid={el["Identifier"]:el["Predicate"] for el in src['Model']['Driver']['Elements']}
    for el in out['Model']['Driver']['Elements']:
        el["Predicate"]=byid[labels[mapped[el["Identifier"]]]]
    data=save_like(stock,out)
    c,cf,cp=layout(load(data))
    require(all(c[cf[i]]==b[bf[j]] for i,j in relation.items()) and cp==ap, "Failed output verification")
    if verbose:
        print("Verified all 25 static source bindings. Reassigned",sum(a[x]!=mapped[x] for x in a),"of 18 predicates.")
        print("Factory axis scaling and button definitions retained. Live response and orientation are untested.")
    return data

def events(profile):
    entries=profile['Model']['Driver']['Input']['GamepadEventFields']
    result={int(e['ExtendedIndex']):e for e in entries}
    require(len(entries)==len(result)==25 and set(result)==set(range(25)),"Unexpected event fields")
    return result

def constant(value):
    return {'Type':'Constant','Value':value}

def direction(name,low):
    # Two adjacent neutral input codes at the center of the 8-bit range.
    # Keep a [0,1] strength for each direction. Only one side can be active.
    start,finish=(127,0) if low else (128,255)
    return {
        'Type':'Interpolate',
        'InputExpression':{
            'Type':'Clamp',
            'InputExpression':{'Type':'InputElementValue','ElementIdentifier':name,'ScaleType':'Logical'},
            'MinExpression':constant(min(start,finish)),
            'MaxExpression':constant(max(start,finish)),
        },
        'InputMinExpression':constant(start),'InputMaxExpression':constant(finish),
        'OutputMinExpression':constant(0),'OutputMaxExpression':constant(1),
    }

def simulate(expr,raw):
    # Offline check of the generated arithmetic only. IOHID readings are not
    # observable through this helper. It assumes the declared logical range.
    kind=expr['Type']
    def val(k):
        return simulate(expr[k+'Expression'],raw)
    if kind=='Constant': return float(expr['Value'])
    if kind=='InputElementValue':
        require(expr['ScaleType']=='Logical','Unexpected value mode')
        return raw
    if kind=='Clamp': return min(val('Max'),max(val('Min'),val('Input')))
    if kind=='Interpolate':
        a,b=val('InputMin'),val('InputMax')
        require(a!=b,'Empty interpolator range')
        return val('OutputMin')+(val('Input')-a)*(val('OutputMax')-val('OutputMin'))/(b-a)
    raise ValueError('Unknown operation in new mapping')

def adjust_sticks(baseline,default,verbose=True):
    prior=load(baseline)
    target=load(default)
    oldrules,oldsrc,oldphysical=layout(prior)
    mgxrules,mgxsrc,mgxphysical=layout(target)
    oldevents=events(prior)
    new=copy.deepcopy(prior)
    out=events(new)
    source=events(target)
    # Resolve by physical names. Factory and downloaded element identifiers
    # may differ even for the same physical control.
    pos={control:i for i,control in oldphysical.items()}
    refpos={control:i for i,control in mgxphysical.items()}
    require(len(pos)==len(refpos)==25 and pos.keys()==refpos.keys(), 'Physical control list changed.')
    tests=[]
    touched=set()
    for side,offset in (('LEFT',0),('RIGHT',2)):
        for axis,slot,directions in (('X',offset,('Left','Right')),('Y',offset+1,('Up','Down'))):
            pair=[]
            for low,word in zip((True,False),directions):
                control=(side+'_THUMBSTICK',word+'ValueSource')
                i,j=pos[control],refpos[control]
                name=oldsrc[i]
                require(oldrules[name]==mgxrules[mgxsrc[j]]==(2,slot),'Unexpected stick slot for '+str(control))
                vals=[e for e in nodes(source[j]['SourceExpression']) if e.get('Type')=='InputElementValue']
                require(len(vals)==1 and vals[0].get('ScaleType')=='Logical','MGX input mode changed.')
                out[i]['SourceExpression']=direction(name,low)
                pair.append(i)
                touched.add(i)
            require(oldsrc[pair[0]]==oldsrc[pair[1]],'Stick axis references different inputs')
            tests.append(tuple(pair))
    require(len(touched)==8, 'Expected exactly eight stick directions.')
    encoded=save_like(baseline,new)
    actual=load(encoded)
    newfields=events(actual)
    require(layout(actual)==(oldrules,oldsrc,oldphysical),'An axis binding changed')
    total=0
    for minus,plus in tests:
        for raw in range(256):
            low=simulate(newfields[minus]['SourceExpression'],raw)
            high=simulate(newfields[plus]['SourceExpression'],raw)
            expect=max(0,raw-128)/127.0-max(0,127-raw)/127.0
            require(0<=low<=1 and 0<=high<=1 and low*high==0 and abs((high-low)-expect)<1e-10,
                    'Unexpected directional value at sample '+str(raw))
            total+=2
    # Put only the previous stick expressions back in a decoded copy. Every
    # other part must then be identical to the known, working trial profile.
    for i in touched:
        newfields[i]['SourceExpression']=oldevents[i]['SourceExpression']
    require(actual==prior,'Unexpected change outside stick scaling')
    if verbose:
        print('Stick test | 0 to 255 logical range | 127 and 128 neutral |',total,'offline checks passed')
        print('All 17 other fields, physical controls and the driver bindings are unchanged.')
    return encoded

def make_profile(stock,default,verbose=True):
    baseline=baseline_profile(stock,default,False)
    return adjust_sticks(baseline,default,verbose)


def save_recovery(old,new,profile):
    STATE.mkdir(mode=0o700,parents=True,exist_ok=True)
    require(not STATE.is_symlink() and STATE.is_dir() and STATE.stat().st_uid==os.getuid()
            and STATE.stat().st_mode & 0o077 == 0, "Backup directory must be private and owned by this account.")
    for name,data in [('original.plist',old),('installed.plist',new),('profile.plist',profile)]:
        path=STATE/name
        if not path.exists():
            with tempfile.NamedTemporaryFile(dir=STATE) as fp:
                fp.write(data)
                fp.flush()
                os.fsync(fp.fileno())
                os.link(fp.name,path)
        require(not path.is_symlink() and path.is_file() and path.stat().st_uid==os.getuid()
                and path.stat().st_mode & 0o077 == 0 and path.read_bytes()==data,
                "Different or non-private recovery file. No overwrite.")
    fd=os.open(STATE,os.O_RDONLY)
    try: os.fsync(fd)
    finally: os.close(fd)
    print("Recovery data verified under ~/.local/state/mgx-install/.",flush=True)

PID_LOOKUP = r'''# Output a single exact PID or 'idle'. Do not send the process listing over SSH.
# Validate the listing against our own shell to distinguish a failed ps from idle.
gc_pid() {
    usable=no
    for format in 'pid=,comm=' 'pid=,command=' 'pid=,args='; do
        rows=$(ps -Aww -o "$format" 2>/dev/null) || continue
        found=''
        has_shell=no
        while read -r proc_pid executable unused; do
            case "$proc_pid" in ''|*[!0-9]*|0*|1) continue;; esac
            [ "$proc_pid" != "$$" ] || has_shell=yes
            case "$executable" in
                GameControllerConfigService|/System/Library/*/GameControllerConfigService|/usr/libexec/GameControllerConfigService)
                    if [ -n "$found" ] && [ "$found" != "$proc_pid" ]; then
                        echo 'Multiple controller configuration helpers. Stopping.' >&2
                        return 1
                    fi
                    found=$proc_pid
                    ;;
            esac
        done <<LIST
$rows
LIST
        [ "$has_shell" = yes ] || continue
        usable=yes
        if [ -n "$found" ]; then printf '%s\n' "$found"; return 0; fi
    done
    if [ "${usable:-no}" = yes ]; then echo idle; return 0; fi
    echo 'Cannot verify process listing on this device.' >&2
    return 1
}
'''
READ = r'''
set -eu
emit() { printf '\n::MGX-PERSIST-7ba82319::\n'; }
cd "$bundle" || { echo "Tested MobileAsset unavailable. The database may have changed." >&2; exit 2; }
[ "$(pwd -P)" = "$bundle" ] || exit 2
for f in Info.plist "$gcf" "$stock" "Personalities/8BitDo/UltimateMGX/Default.plist"; do
    [ -f "$f" ] && [ ! -L "$f" ] || { echo "Missing expected file $f" >&2; exit 2; }
    cat "$f"
    emit
done
for f in Personalities/8BitDo/UltimateMGX/MGX16Local.plist "$backup"; do
    if [ -e "$f" ] || [ -L "$f" ]; then
        [ -s "$f" ] && [ -f "$f" ] && [ ! -L "$f" ] || { echo "Unexpected file at $f" >&2; exit 2; }
        cat "$f"
    fi
    emit
done
for p in Personalities/8BitDo/UltimateMGX/MGXSticksTrial.plist Personalities/8BitDo/UltimateMGX/MGX16Trial.plist "$root/.mgx-sticks-trial-7ba82319" "$root/.mgx16-trial-7ba82319" "$root/.mgx-trial-7ba82319"; do
    if [ -e "$p" ] || [ -L "$p" ]; then
        echo "A temporary test or its recovery folder is still present. Finish that test before installing." >&2
        exit 3
    fi
done
'''
RECEIVE = r'''
read_packet() {
    IFS= read -r old && IFS= read -r new && IFS= read -r profile && IFS= read -r endtag || return 1
    [ "$endtag" = "$expected" ] || return 1
    [ "${#old}:${#new}:${#profile}" = "$sizes" ] || return 1
    for value in "$old" "$new" "$profile"; do
        case "$value" in ''|*[!A-Za-z0-9+/=]*) return 1;; esac
    done
    [ "$old" != "$new" ]
}
'''
TRANSACTION = PID_LOOKUP + RECEIVE + r'''
set -eu
umask 077
die() { echo "STOP: $*" >&2; exit 1; }
[ "$(id -u)" = 0 ] || die "iPad sudo required."
tools="base64 tr cp mv mkdir rmdir rm ln sleep ps"
for tool in $tools; do
    command -v "$tool" >/dev/null || die "Missing $tool. No change made."
done
if [ "$(printf 'T0s=' | base64 -d 2>/dev/null || :)" = OK ]; then decode=-d
elif [ "$(printf 'T0s=' | base64 -D 2>/dev/null || :)" = OK ]; then decode=-D
else die "No compatible base64 decoder"; fi
b64() { base64 < "$1" | tr -d '[:space:]'; }
read_packet || die "Incomplete controller data on stdin. No controller changes."
# Check the exact values in memory against a digest provided separately in
# the SSH command. A transfer file checked before sudo may have changed.
packet_digest() {
    if command -v sha256sum >/dev/null 2>&1; then
        digest=$(sha256sum) || return 1
        printf '%s' "${digest%% *}"
    elif command -v shasum >/dev/null 2>&1; then
        digest=$(shasum -a 256) || return 1
        printf '%s' "${digest%% *}"
    elif command -v openssl >/dev/null 2>&1; then
        digest=$(openssl dgst -sha256) || return 1
        printf '%s' "${digest##* }"
    else
        return 1
    fi
}
actual=$(printf '%s\n' "$old" "$new" "$profile" "$endtag" | packet_digest) ||
    die "Need a working sha256sum, shasum or openssl on device. No controller changes."
[ "$actual" = "$packet_sha256" ] || die "Transfer digest mismatch. No controller changes."
file="$bundle/Info.plist"
[ -f "$file" ] && [ ! -L "$file" ] && [ ! -L "$bundle" ] || die "Bundle changed or missing."
cd "$bundle" || die "Cannot enter the bundle."
[ "$(pwd -P)" = "$bundle" ] || die "Unexpected mount or redirected path."
cd / || exit 1
pdo="$bundle/Personalities/8BitDo/UltimateMGX"
cd "$pdo" || die "No MGX directory."
[ "$(pwd -P)" = "$pdo" ] || die "Unexpected MGX directory."
cd / || exit 1
target="$pdo/MGX16Local.plist"
dir="$root/.$expected"
stage="$dir/index"
candidate="$dir/profile"
same() { [ -f "$1" ] && [ ! -L "$1" ] && [ "$(b64 "$1")" = "$2" ]; }
absent() { [ ! -e "$1" ] && [ ! -L "$1" ]; }
gone() {
    ! kill -0 "$1" 2>/dev/null
}
retire() {
    # Revalidate the ID immediately before every signal. No use of killall.
    case "$1" in ''|*[!0-9]*|0*|1) return 1;; esac
    if gone "$1"; then return 0; fi
    [ "$(gc_pid)" = "$1" ] || return 1
    echo "Asking GameControllerConfigService PID $1 to exit."
    kill -TERM "$1" 2>/dev/null || gone "$1" || return 1
    for tick in 1 2 3 4 5; do
        gone "$1" && return 0
        sleep 1 || return 1
    done
    gone "$1" && return 0
    if [ "$force" != 1 ]; then
        echo "PID $1 is still running after 5 seconds. No forced stop was authorized."
        return 1
    fi
    [ "$(gc_pid)" = "$1" ] || return 1
    echo "The same configuration helper is still active. Forcing only PID $1 to exit."
    kill -KILL "$1" 2>/dev/null || gone "$1" || return 1
    for tick in 1 2 3; do
        gone "$1" && return 0
        sleep 1 || return 1
    done
    gone "$1"
}
# A previous timed trial must finish before either operation. Its exit
# handler would otherwise race this one.
for x in "$pdo/MGXSticksTrial.plist" "$pdo/MGX16Trial.plist" "$root/.mgx-sticks-trial-7ba82319" "$root/.mgx16-trial-7ba82319" "$root/.mgx-trial-7ba82319"; do
    absent "$x" || die "Finish the previous controller trial first."
done
absent "$backup" || same "$backup" "$old" || die "Unexpected backup. No changes."
absent "$target" || same "$target" "$profile" || die "Profile changed. No changes."
case "$action" in
    install)
        same "$file" "$old" || die "Index changed since preflight. No changes."
        absent "$target" || die "Local profile already exists. Run status."
        ;;
    uninstall)
        same "$file" "$new" || same "$file" "$old" || die "Index changed. No changes."
        ;;
    *) die "Unknown action.";;
esac
before=$(gc_pid) || die "Cannot verify helper. No changes."
# Only our new, private staging directory may be cleaned up. A hard link
# retains the original index and file metadata after atomic replacement.
mkdir -m 700 "$dir" || die "Cannot stage the transaction."
made_backup=no
made_profile=no
published=no
committed=no
refresh_helper() {
    p=$(gc_pid) || return 1
    if [ "$p" = idle ]; then
        echo "Configuration helper idle. It can start on reconnect."
        return 0
    fi
    retire "$p" || return 1
    echo "Configuration helper PID $p exited."
}
rollback_install() {
    if [ "$published" = yes ] && same "$file" "$new"; then
        same "$backup" "$old" || return 1
        same "$file" "$new" || return 1
        mv -f "$backup" "$file" || return 1
    fi
    same "$file" "$old" || return 1
    if [ "$made_profile" = yes ] && ! absent "$target"; then
        same "$target" "$profile" || return 1
        rm "$target" || return 1
    fi
    if [ "$made_backup" = yes ] && ! absent "$backup"; then
        same "$backup" "$old" || return 1
        rm "$backup" || return 1
    fi
    same "$file" "$old" && absent "$target" || return 1
    echo "Original index verified. Local controller profile absent."
    return 0
}
finish() {
    rc=$?
    trap - EXIT
    trap '' HUP TERM INT
    if [ "$action" = install ] && [ "$committed" != yes ]; then
        if ! rollback_install; then
            echo "Could not confirm rollback. Keep backups and run status." >&2
            rc=2
        fi
    fi
    rm -f "$stage" "$candidate" || rc=2
    rmdir "$dir" || rc=2
    exit "$rc"
}
trap finish EXIT
trap 'exec >/dev/null 2>&1; exit 129' HUP
trap 'exit 130' INT TERM
if [ "$action" = install ]; then
    cp -p "$file" "$candidate"
    printf '%s' "$profile" | base64 "$decode" > "$candidate"
    same "$candidate" "$profile" || die "Profile failed staging."
    cp -p "$file" "$stage"
    printf '%s' "$new" | base64 "$decode" > "$stage"
    same "$stage" "$new" || die "Index failed staging."
    same "$file" "$old" || die "Index changed before backup."
    if absent "$backup"; then
        ln "$file" "$backup" || die "Could not preserve the original."
        made_backup=yes
    fi
    same "$backup" "$old" || die "Original backup mismatch."
    absent "$target" || die "Profile appeared during staging."
    ln "$candidate" "$target" || die "Could not publish profile."
    made_profile=yes
    same "$target" "$profile" || die "Profile mismatch."
    same "$file" "$old" || die "An external update interrupted installation."
    # Set the flag first so a signal immediately following mv is recovered.
    published=yes
    mv -f "$stage" "$file"
    same "$file" "$new" || die "Index verification failed."
    refresh_helper || die "Could not retire the helper. Rolling back."
    same "$file" "$new" && same "$target" "$profile" && same "$backup" "$old" || die "Final verification failed."
    committed=yes
    echo "INSTALLED. Tested profile, index and original backup verified byte for byte."
else
    # Restore the original index before removing its now-unused local profile.
    # A lost connection is recoverable by running uninstall again.
    if same "$file" "$new"; then
        if same "$backup" "$old"; then
            ln "$backup" "$stage" || die "Could not stage the original."
        else
            absent "$backup" || die "Unexpected backup."
            cp -p "$file" "$stage"
            printf '%s' "$old" | base64 "$decode" > "$stage"
        fi
        same "$stage" "$old" || die "Original index failed staging."
        same "$file" "$new" || die "Index changed externally."
        mv -f "$stage" "$file"
    fi
    same "$file" "$old" || die "Original index could not be verified."
    if ! absent "$target"; then
        same "$target" "$profile" && same "$file" "$old" || die "Unexpected change. Profile left alone."
        rm "$target"
    fi
    if ! absent "$backup"; then
        same "$backup" "$old" && same "$file" "$old" || die "Unexpected change. Backup left alone."
        rm "$backup"
    fi
    same "$file" "$old" && absent "$target" && absent "$backup" || die "Removal incomplete."
    echo "UNINSTALLED. Original index verified byte for byte. Local profile removed."
    refresh_helper || echo "Original is on disk. The current helper may still be using cached data." >&2
fi
'''

def values(d):
    return ''.join(k+'='+shlex.quote(str(v))+'\n' for k,v in d.items())

def remote_body(action,old,new,profile,observed='unknown',force=False):
    require(re.fullmatch(r'(?:unknown|idle|[0-9]+)',observed), 'Unexpected helper identity.')
    require(action in ('install','uninstall'),'Invalid action')
    require(all(0<len(x)<2000000 for x in (old,new,profile)),"Invalid plist length")
    items=[base64.b64encode(x) for x in (old,new,profile)]
    tag='mgx16-'+secrets.token_hex(16)
    sizes=':'.join(str(len(x)) for x in items)
    packet=b'\n'.join(items+[tag.encode(),b''])
    head=values(dict(expected=tag,sizes=sizes,packet_sha256=sha(packet)))
    body=head+values(dict(force=int(force),observed=observed,action=action,
                          root=ROOT,bundle=BUNDLE,backup=BACKUP))+TRANSACTION
    return body,packet,head,tag

# Write a single private data file as mobile, read it back using the same
# parser as the installer, and compare it byte for byte on the laptop. This SSH
# connection has no PTY. No plist bytes are included in any shell command.
UPLOAD = RECEIVE + r'''
set -eu
umask 077
cd "$HOME" || exit 1
mkdir -m 700 "$slot" || exit 1
discard() {
    if [ -d "$slot" ] && [ ! -L "$slot" ]; then
        rm -f "$slot/data"
        rmdir "$slot"
    fi
}
trap discard EXIT
trap 'exit 1' HUP INT TERM
cat > "$slot/data"
read_packet < "$slot/data" || { echo "Transfer check failed." >&2; exit 1; }
printf '%s\n' "$old" "$new" "$profile" "$endtag"
trap - EXIT HUP INT TERM
'''
OPEN_INPUT = r'''
set -eu
cd "$HOME" || exit 1
[ -d "$slot" ] && [ ! -L "$slot" ] && [ -f "$slot/data" ] && [ ! -L "$slot/data" ] || exit 1
# Open and unlink as mobile before sudo. The unlinked file is only data
# on stdin. The normal sudo authentication prompt uses the SSH terminal.
exec 3< "$slot/data"
rm "$slot/data"
rmdir "$slot"
'''
DISCARD = r'''
set -eu
cd "$HOME" || exit 1
if [ -d "$slot" ] && [ ! -L "$slot" ]; then
    rm -f "$slot/data"
    rmdir "$slot"
fi
'''

def commands(transfer):
    body,packet,head,tag=transfer
    require(re.fullmatch('mgx16-[0-9a-f]{32}',tag),"Invalid transfer ID")
    location=values(dict(slot='.'+tag))
    def shell(content):
        return PATH+'sh -c '+shlex.quote(location+content)
    # Leave the controlling terminal available to sudo, without handling
    # either the SSH or sudo password in Python.
    return (shell(head+UPLOAD),
            shell(OPEN_INPUT+'exec sudo sh -c '+shlex.quote(body)+' <&3 3<&-\n'),
            shell(DISCARD))

def optional(path):
    require(not path.is_symlink(),"Unexpected backup symlink at "+str(path))
    if not path.exists(): return None
    require(path.is_file() and 0<path.stat().st_size<2000000,"Invalid backup "+str(path))
    return path.read_bytes()

def inspect_snapshot(data,action):
    parts=data.split(b'\n::MGX-PERSIST-7ba82319::\n')
    require(len(parts)==7 and parts[-1]==b'',"Incomplete preflight read.")
    live,gcf,stock,default,present,backup,_=parts
    version=str(load(gcf)['CFBundleVersion'])
    require(not backup or sha(backup)==HASH,"The on-device backup is different. Stopping.")
    if sha(live)==HASH:
        old=live
    else:
        old=backup or optional(STATE/'original.plist')
        require(old and sha(old)==HASH,"Missing verified original. Keep the Linux recovery folder.")
    new=index(old)
    require(live in (old,new),"Unexpected index contents. An update or another edit may have occurred. No overwrite.")
    if action in ('check','install'):
        require(version=='10.6.3',"GameControllerFoundation version changed. No installation.")
    print('Database 11.1.1 | GameControllerFoundation',ascii(version))
    if not present and live==old and not backup and action in ('status','uninstall'):
        return 'original',None
    archived=optional(STATE/'profile.plist')
    rebuilt=make_profile(stock,default,action=='check')
    # Use an exact hash from the successful original hardware trial. If a
    # different Python plist serializer produces different bytes, fail closed.
    profile=present or archived or rebuilt
    require(load(profile)==load(rebuilt),"Profile differs from the validated stick mapping. No overwrite.")
    require(sha(profile)==PROFILE_HASH,"Profile hash differs from the hardware-tested profile. No changes made.")
    if archived and action == 'install':
        require(archived == profile, "Archived profile differs. No overwrite.")
    if live==new:
        state='installed' if present else 'missing-profile'
    else:
        state='partial' if present or backup else 'original'
    print("Profile SHA-256",sha(profile))
    if state=='installed':
        print("Original index backup on iPad", "verified" if backup else "missing. Keep the local recovery files.")
        if action == 'check':
            require(backup, "On-device backup missing. Keep local recovery files and review status.")
    return state,(old,new,profile)

def read(action):
    script=values(dict(bundle=BUNDLE,root=ROOT,stock=STOCK,gcf=GCF,backup=BACKUP))+READ
    print('Checking the controller files over SSH.',flush=True)
    data=subprocess.check_output(ssh_argv(PATH+'sh -c '+shlex.quote(script)))
    return inspect_snapshot(data,action)

def transfer_run(transfer):
    upload,apply,discard=commands(transfer)
    packet=transfer[1]
    print('Transferring data as mobile. SSH may prompt again.',flush=True)
    echo=subprocess.check_output(ssh_argv(upload),input=packet)
    if echo!=packet:
        subprocess.call(ssh_argv(discard))
        raise ValueError('Incomplete transfer. No controller changes.')
    print('Transfer verified. Use the SSH and iPad sudo prompts. Keep the device awake.',flush=True)
    code=subprocess.call(ssh_argv(apply,tty=True))
    if code:
        # Only the random mobile-owned transfer directory can be removed here.
        subprocess.call(ssh_argv(discard))
        raise ValueError('Action stopped. Check the messages above and run mgx-install.py --host YOUR_HOST status.')

def run():
    global HOST
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--host', required=True, help='SSH destination, e.g. mobile@your-ipad.local or an SSH config alias')
    ap.add_argument('action',choices=('status','check','install','uninstall'),nargs='?',default='status')
    ap.add_argument('--force-helper',action='store_true',
        help='If normal exit fails, allow a forced stop of only the rechecked controller configuration helper PID.')
    opt=ap.parse_args()
    if not valid_host(opt.host):
        ap.error('Invalid SSH destination. Use an SSH config alias for custom ports or options.')
    HOST=opt.host
    if opt.action in ('install','uninstall'):
        print("Close controller games and turn the MGX off until Done.",flush=True)
    state,files=read(opt.action)
    print({'original':'ORIGINAL. Stock index verified. No persistent MGX profile.',
           'installed':'INSTALLED. Local MGX profile and matching index verified on disk.',
           'partial':'PARTIAL. Original index with leftover profile or backup. Use uninstall to clean up.',
           'missing-profile':'INCOMPLETE. The profile is missing. Use uninstall to restore the index.'}[state])
    if opt.action=='check':
        require(state in ('original', 'installed'),
                'Incomplete installation. Preserve the backups and review status before attempting recovery.')
        print('CHECK PASSED. The selected profile matches the tested SHA-256. No controller files written.')
        return
    if opt.action=='status': return
    if opt.action=='install' and state=='installed':
        print("Already installed. No changes.")
        return
    if opt.action=='uninstall' and state=='original':
        print("Already uninstalled. No changes.")
        return
    require(opt.action=='uninstall' or state=='original',
            "Review the incomplete state and backups. Use uninstall before reinstalling.")
    require(sys.stdin.isatty(),"Use an interactive terminal for iPad sudo.")
    old,new,profile=files
    if opt.action=='install':
        save_recovery(old,new,profile)
        print("Installing the MGX profile. Only the MGX record changes.")
    else:
        print("Restoring the original controller index. Local backups will be kept.")
    if opt.force_helper:
        print("If necessary the verified GameControllerConfigService process will be force-stopped.")
    transfer_run(remote_body(opt.action,old,new,profile,force=opt.force_helper))
    print('Done. Run status to confirm the on-disk state, then reconnect the MGX.')

if __name__=='__main__':
    try: run()
    except subprocess.CalledProcessError:
        sys.exit("SSH step failed. Check the error above. Use mgx-install.py --host YOUR_HOST status to verify.")
    except (OSError,ValueError,KeyError,TypeError,AttributeError,plistlib.InvalidFileException,EOFError) as e:
        sys.exit('Stopped. '+ascii(str(e)))
    except KeyboardInterrupt:
        sys.exit("Interrupted. Run mgx-install.py --host YOUR_HOST status when connected.")
