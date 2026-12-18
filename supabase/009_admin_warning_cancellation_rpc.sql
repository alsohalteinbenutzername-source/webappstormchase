-- Route warning cancellation through a narrowly scoped admin RPC.
-- Apply after 007_warning_admin_and_moderation.sql.

drop policy if exists "StormChase admins can update community warnings"
    on public.storm_warnings;
revoke update on public.storm_warnings from authenticated;

create or replace function public.cancel_storm_warning(p_warning_id uuid)
returns void
language plpgsql
security definer
set search_path = ''
as $$
begin
    if not public.is_stormchase_admin() then
        raise exception using errcode = '42501',
            message = 'Only StormChase administrators can cancel warnings.';
    end if;

    update public.storm_warnings
    set status = 'cancelled'
    where id = p_warning_id
      and status = 'active'
      and is_official = false;

    if not found then
        raise exception using errcode = 'P0002',
            message = 'Active community warning was not found.';
    end if;
end;
$$;

revoke all on function public.cancel_storm_warning(uuid) from public, anon;
grant execute on function public.cancel_storm_warning(uuid) to authenticated;
