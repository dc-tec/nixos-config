{
  config,
  lib,
  pkgs,
  ...
}:
let
  cfg = config.dc-tec.development.goCache;
  positive =
    default: description:
    lib.mkOption {
      type = lib.types.ints.positive;
      inherit default description;
    };
  trimmer = pkgs.callPackage ./gocachetrim.nix { };
  settings = pkgs.writeText "build-storage.json" (
    builtins.toJSON {
      inherit (cfg)
        dryRun
        highWatermarkGiB
        targetSizeGiB
        minimumAgeHours
        ;
      go = "${pkgs.go}/bin/go";
      trim = "${trimmer}/bin/gocachetrim";
    }
  );
  command =
    name:
    pkgs.writeShellScriptBin name ''
      exec ${pkgs.python3}/bin/python3 -I ${./policy.py} ${settings} ${name} "$@"
    '';
  disk = command "build-disk";
  cache = command "go-cache-policy";
in
{
  options.dc-tec.development.goCache = {
    enable = lib.mkOption {
      type = lib.types.bool;
      default = config.dc-tec.development-packages.tools.go;
      description = "Install the local disk preflight and schedule Go cache checks.";
    };
    dryRun = lib.mkOption {
      type = lib.types.bool;
      default = true;
      description = "Report proposed evictions without deleting cache entries.";
    };
    highWatermarkGiB = positive 20 "Start size-based eviction at this allocated size in GiB.";
    targetSizeGiB = positive 16 "Stop eviction at this size in GiB or when only protected entries remain.";
    minimumAgeHours = positive 3 "Protect entries with newer modification times for this many hours.";
    checkIntervalMinutes = positive 30 "Minutes between scheduled cache checks.";
  };

  config = lib.mkIf cfg.enable {
    assertions = [
      {
        assertion = cfg.targetSizeGiB < cfg.highWatermarkGiB;
        message = "Go cache targetSizeGiB must be less than highWatermarkGiB.";
      }
    ];
    home-manager.users.${config.dc-tec.user.name} = {
      home.packages = [
        disk
        cache
      ];
      launchd.agents.go-cache-policy = {
        enable = true;
        domain = "user";
        config = {
          ProgramArguments = [
            "${cache}/bin/go-cache-policy"
            "trim"
          ];
          StartInterval = cfg.checkIntervalMinutes * 60;
          ProcessType = "Background";
        };
      };
    };
  };
}
