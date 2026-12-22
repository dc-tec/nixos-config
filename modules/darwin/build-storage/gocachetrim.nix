{ buildGoModule, fetchFromGitHub }:
buildGoModule {
  pname = "gocachetrim";
  version = "0-unstable-2026-12-09";

  src = fetchFromGitHub {
    owner = "dotwaffle";
    repo = "gocachetrim";
    rev = "4058752bd1725334060af49754c2df4d8731e606";
    hash = "sha256-HMw7nl1aEqLDvCUfsmwpQVxTGQHatIpmI4ml6QEqCIY=";
  };

  vendorHash = null;
}
