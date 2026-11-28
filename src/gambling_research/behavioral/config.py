from dataclasses import asdict,dataclass
from decimal import Decimal
from pathlib import Path
import tomllib


@dataclass(frozen=True)
class BehavioralConfig:
    status: str = "descriptive_eda_implemented"
    loss_definition: str = "complete_round_win_amount_less_than_bet_amount"
    loss_run_reset_on_non_loss: bool = True
    loss_run_reset_on_deposit: bool = True
    loss_run_reset_on_session_boundary: bool = True
    loss_run_reset_on_funding_change: bool = True
    ambiguous_events_break_continuity: bool = True
    large_win_gross_stake_multiple: Decimal = Decimal(10)
    large_win_threshold_provisional: bool = True
    zero_stake_rounds: str = "report_separately"
    response_horizon_rounds: int = 10
    response_stop_on_funding_change: bool = True
    response_stop_on_session_boundary: bool = True
    response_stop_on_ambiguous_event: bool = True
    report_truncated_follow_up: bool = True
    loss_to_deposit_mode: str = "unconfigured"
    max_examples: int = 100

    def __post_init__(self):
        for name in ("loss_run_reset_on_non_loss","loss_run_reset_on_deposit","loss_run_reset_on_session_boundary", "loss_run_reset_on_funding_change","ambiguous_events_break_continuity","response_stop_on_funding_change","response_stop_on_session_boundary","response_stop_on_ambiguous_event","report_truncated_follow_up"):
            if getattr(self,name) is not True:
                raise ValueError(f"{name}=true is required by the implemented, agreed definition")
        if self.loss_definition!="complete_round_win_amount_less_than_bet_amount" or self.zero_stake_rounds!="report_separately":
            raise ValueError("Unsupported loss or zero-stake definition")
        if not self.large_win_gross_stake_multiple.is_finite() or self.large_win_gross_stake_multiple<=0:
            raise ValueError("Large-win multiple must be finite and positive")
        if isinstance(self.response_horizon_rounds,bool) or not isinstance(self.response_horizon_rounds,int) or self.response_horizon_rounds<1:
            raise ValueError("response_horizon_rounds must be a positive integer")
        if isinstance(self.max_examples,bool) or not isinstance(self.max_examples,int) or self.max_examples<0:
            raise ValueError("max_examples must be a nonnegative integer")
        if self.loss_to_deposit_mode not in ("unconfigured","session_gap","next_deposit"):
            raise ValueError("Unsupported loss_to_deposit_mode")

    @classmethod
    def load(cls,path: Path):
        with path.open('rb') as f:values=tomllib.load(f)
        if 'large_win_gross_stake_multiple' in values:
            values['large_win_gross_stake_multiple']=Decimal(str(values['large_win_gross_stake_multiple']))
        return cls(**values)

    def to_dict(self):
        result=asdict(self);result['large_win_gross_stake_multiple']=str(self.large_win_gross_stake_multiple)
        return result
