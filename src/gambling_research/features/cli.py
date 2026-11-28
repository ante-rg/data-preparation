import argparse
from dataclasses import replace
from pathlib import Path
from .config import FeatureConfig
from .cutoffs import load_cutoffs
from .export import export_features,write_cutoff_template
from ..config import ValidationConfig
from ..eda.config import EDAConfig
from ..behavioral.config import BehavioralConfig


def main():
    parser=argparse.ArgumentParser(description='Merged full-history or explicit-cutoff feature sets; no model fitting')
    parser.add_argument('--raw-root',type=Path,default=Path('data/raw'))
    parser.add_argument('--packages',nargs='+',default=['p1','p2'])
    parser.add_argument('--mode',choices=['full_history','explicit_cutoff'])
    parser.add_argument('--cutoffs',type=Path)
    parser.add_argument('--cutoff-template',type=Path)
    parser.add_argument('--out',type=Path,default=Path('data/processed/features'))
    parser.add_argument('--feature-config',type=Path,default=Path('config/features.toml'))
    parser.add_argument('--validation-config',type=Path,default=Path('config/validation_v4.toml'))
    parser.add_argument('--eda-config',type=Path,default=Path('config/eda_v4.toml'))
    parser.add_argument('--behavioral-config',type=Path,default=Path('config/behavioral.toml'))
    parser.add_argument('--time-series',action=argparse.BooleanOptionalAction,
                        help='Include the catch22 time-series group in the feature bundle')
    parser.add_argument('--catch22-min-length',type=int,
                        help='Minimum length of contiguous signal runs for catch22')
    args=parser.parse_args()
    try:
        if args.cutoff_template:
            if args.cutoffs:raise ValueError('Choose template creation or extraction')
            count=write_cutoff_template(args.raw_root,args.packages,args.cutoff_template)
            print(f'Prepared {count} account rows with blank cutoffs: {args.cutoff_template}')
            return
        config=FeatureConfig.load(args.feature_config)
        if args.mode:config=replace(config,history_mode=args.mode)
        if args.time_series is not None:config=replace(config,time_series_enabled=args.time_series)
        if args.catch22_min_length is not None:config=replace(config,catch22_min_length=args.catch22_min_length)
        if config.history_mode=='explicit_cutoff' and not args.cutoffs:raise ValueError('--cutoffs is required for explicit_cutoff mode')
        if config.history_mode=='full_history' and args.cutoffs:raise ValueError('--cutoffs requires --mode explicit_cutoff')
        result=export_features(args.raw_root,args.packages,load_cutoffs(args.cutoffs) if args.cutoffs else None,args.cutoffs,args.out,
            config,ValidationConfig.load(args.validation_config),
            EDAConfig.load(args.eda_config),BehavioralConfig.load(args.behavioral_config))
        print(f"Exported {result['observations']} aligned observations across {len(result['feature_counts'])} feature sets: {args.out}")
    except (ValueError,OSError) as exc:parser.error(str(exc))

if __name__=='__main__':main()
