{ config, pkgs, ... }:
let
  user = config.dc-tec.user;
  # Keep the renderer on the locked nixpkgs versions. System overlays
  # otherwise rebuild the Python and Rust build tools for the math parser.
  readerPackages = import pkgs.path {
    inherit (pkgs.stdenv.hostPlatform) system;
    config = { };
    overlays = [ ];
  };
  impactIndex = pkgs.buildGoModule {
    pname = "impact-index";
    version = "1";
    src = ./impact-index;
    vendorHash = null;
    env.CGO_ENABLED = 0;
  };
in
{
  # Link the files individually so the directory can also hold the private catalog.
  home-manager.users.${user.name}.xdg.configFile = {
    "rex" = {
      source = ./files;
      recursive = true;
    };
    "rex/impact-index".source = "${impactIndex}/bin/impact-index";
    "rex/markdown-reader".source = readerPackages.callPackage ./reader { };
  };

  # SOPS encrypts the whole JSON document, including workspace names.
  sops.secrets.rex-workspaces = {
    sopsFile = ../../../../secrets/rex-workspaces.bin;
    format = "binary";
    owner = user.name;
    mode = "0600";
    path = "${user.homeDirectory}/.config/rex/workspaces.local.json";
  };
}
