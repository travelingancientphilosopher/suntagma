# DRAFT Homebrew formula (untested). Put it in your own tap:
#     brew tap-new YOURNAME/suntagma      # makes a local tap; push it to GitHub as YOURNAME/homebrew-suntagma
#     cp packaging/homebrew/suntagma.rb "$(brew --repository)/Library/Taps/yourname/homebrew-suntagma/Formula/"
# Then:   brew install yourname/suntagma/suntagma        and start it with   suntagma
# Replace OWNER, the tag and the sha256 (curl -sL <url> | shasum -a 256) once the repository is on GitHub.
class Suntagma < Formula
  desc "Local editing app for an edited volume written in pandoc Markdown"
  homepage "https://github.com/travelingancientphilosopher/suntagma"
  url "https://github.com/travelingancientphilosopher/suntagma/archive/refs/tags/v0.1.0.tar.gz"
  sha256 "REPLACE_WITH_SHA256_OF_THE_TARBALL"
  version "0.1.0"

  depends_on "git"
  depends_on "pandoc"
  depends_on "python@3.12"

  def install
    libexec.install Dir["*.py", "*.js", "*.sh", "VERSION"]
    py = Formula["python@3.12"].opt_bin/"python3.12"
    system py, "-m", "venv", libexec/"venv"
    system libexec/"venv/bin/python3", "-m", "pip", "install", "--quiet", "-r", "packaging/requirements.txt"
    chmod 0755, libexec/"launch.sh"
    (bin/"suntagma").write_env_script libexec/"launch.sh", VOLUME_PYTHON: libexec/"venv/bin/python3"
  end

  def caveats
    <<~EOS
      Start the app with:  suntagma
      For PDF output also install TinyTeX or MacTeX; the app's Setup page can do it.
      Optional helpers:    brew install vale languagetool
    EOS
  end

  test do
    assert_match "volume", shell_output("#{libexec}/venv/bin/python3 #{libexec}/volume.py --help")
  end
end
