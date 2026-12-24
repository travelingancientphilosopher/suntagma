# DRAFT Homebrew cask (untested) for the double-click app, in the same tap (Casks/suntagma.rb).
# It needs the .dmg from `packaging/build_app.sh --dmg` uploaded as a GitHub release asset, ideally signed and notarized.
#     brew install --cask yourname/suntagma/suntagma
cask "suntagma" do
  arch arm: "arm64", intel: "x86_64"

  version "0.1.0"
  sha256 arm:   "REPLACE_ARM64_SHA256",
         intel: "REPLACE_X86_64_SHA256"

  url "https://github.com/travelingancientphilosopher/suntagma/releases/download/v#{version}/Suntagma-#{version}-#{arch}.dmg"
  name "Suntagma"
  desc "Local editing app for an edited volume written in pandoc Markdown"
  homepage "https://github.com/travelingancientphilosopher/suntagma"

  depends_on macos: ">= :big_sur"

  app "Suntagma.app"

  zap trash: [
    "~/.config/suntagma",
    "~/.config/volume-editor",
    "~/Library/Logs/Suntagma.log",
  ]
end
