#!/bin/bash
# Build with the owner's Developer ID, notarize, staple, and package locally.
# Apple credentials stay in the named notarytool Keychain profile.
set -euo pipefail
cd "$(dirname "$0")/.."
if [ "$(uname -s)" != Darwin ]; then echo "Release builds require macOS." >&2; exit 1; fi
: "${APRIL_SIGN_IDENTITY:?Set APRIL_SIGN_IDENTITY to your Developer ID Application identity.}"
: "${APRIL_NOTARY_PROFILE:?Set APRIL_NOTARY_PROFILE to your notarytool Keychain profile.}"
if [[ "$APRIL_SIGN_IDENTITY" != "Developer ID Application:"* ]]; then
  echo "A Developer ID Application identity is required for notarization." >&2; exit 1
fi
./install.sh
release_app="$PWD/.april-build/dist/APRIL.app"
release_arch="$(uname -m)"
version=$(/usr/libexec/PlistBuddy -c "Print CFBundleShortVersionString" "$release_app/Contents/Info.plist")
if [[ -z "$version" ]]; then
  echo "The built application has an empty CFBundleShortVersionString." >&2; exit 1
fi
release_zip="$PWD/.april-build/APRIL-${version}-${release_arch}.zip"
/usr/bin/ditto -c -k --keepParent "$release_app" "$release_zip"
/usr/bin/xcrun notarytool submit "$release_zip" --keychain-profile "$APRIL_NOTARY_PROFILE" --wait
/usr/bin/xcrun stapler staple "$release_app"
/usr/bin/xcrun stapler validate "$release_app"
/usr/bin/codesign --verify --deep --strict "$release_app"
/usr/sbin/spctl --assess --type execute --verbose "$release_app"
/usr/bin/ditto -c -k --keepParent "$release_app" "$release_zip"
/usr/bin/shasum -a 256 "$release_zip" > "${release_zip}.sha256"
echo "Signed, notarized archive: $release_zip"
