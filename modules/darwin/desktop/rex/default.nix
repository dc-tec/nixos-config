{ config, ... }:
let
  user = config.dc-tec.user;
in
{
  # Link the files individually so the directory can also hold the private catalog.
  home-manager.users.${user.name}.xdg.configFile."rex" = {
    source = ./files;
    recursive = true;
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
